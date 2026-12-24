"""Rig authoring helpers that work in canvas pixels on puppet.json: rest-space transforms through the
deformer chain, per-region perspective head turns, mesh-level keyforms (lid closing onto a curve, a mouth
opening from a line, a lock bending root→tip) and clipping masks.

Every keyform is computed in canvas px at rest and converted into the owner's parent space, so callers
never deal with rotation-local or warp-normalised coordinates."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image

from .errors import ForgeError
from .puppet import Puppet


class Rig(Puppet):
    """Rest-pose view of a puppet: deformer lookup and canvas <-> local transforms."""

    def __init__(self, project: Path):
        super().__init__(project)
        self.index()

    def index(self) -> None:
        """Rebuilds the lookups and rest transforms; call it after changing pj or a deformer's shape."""
        self.deformers = {d["id"]: d for d in self.pj["deformers"]}
        self.drawables = {d["id"]: d for d in self.pj["drawables"]}
        self.by_name: dict[str, list[str]] = {}
        for d in [*self.pj["drawables"], *self.pj["deformers"]]:
            self.by_name.setdefault(d.get("name") or d["id"], []).append(d["id"])
        self.defaults = {p["id"]: p["default"] for p in self.pj["parameters"]}
        self._lattice: dict[str, np.ndarray] = {}
        self._rotation: dict[str, tuple[np.ndarray, np.ndarray, float]] = {}

    # ------------------------------------------------------------ lookups

    def find(self, name_or_id: str) -> str:
        """The id of a drawable or deformer given its id or unique name."""
        if name_or_id in self.drawables or name_or_id in self.deformers:
            return name_or_id
        found = self.by_name.get(name_or_id, [])
        if len(found) != 1:
            raise ForgeError(f"{len(found)} objects are named {name_or_id!r}" if found else f"no drawable or deformer {name_or_id!r}",
                             "unknown-object", f"use an id: {', '.join(found)}" if found else "forge rig PROJECT lists them")
        return found[0]

    def drawable_id(self, name_or_id: str) -> str:
        found = self.find(name_or_id)
        if found not in self.drawables:
            raise ForgeError(f"{name_or_id!r} is a deformer, not a drawable", "unknown-object")
        return found

    def rest_weights(self, geometry: dict) -> dict[int, float]:
        """Cell index -> weight at the parameters' defaults, which need not be keys."""
        places = []
        for axis in geometry["axes"]:
            place = float(np.interp(self.defaults.get(axis["parameter"], 0.0), axis["keys"], range(len(axis["keys"]))))
            places.append({math.floor(place): 1 - place % 1, math.ceil(place): place % 1} if place % 1 else {int(place): 1.0})
        weights = {i: math.prod(p.get(k, 0.0) for p, k in zip(places, cell["coordinate"])) for i, cell in enumerate(geometry["cells"])}
        return {i: w for i, w in weights.items() if w}

    def _blended(self, did: str, grid: np.ndarray, read: Callable[[str], np.ndarray]) -> np.ndarray:
        """`grid` plus the blend shapes of a deformer whose parameter's default is not their neutral key."""
        total = grid
        for n, shape in enumerate(self.deformers[did].get("blendShapes", [])):
            place = float(np.interp(self.defaults.get(shape["parameter"], 0.0), shape["keys"], range(len(shape["keys"]))))
            limit = min([float(np.interp(self.defaults.get(l["parameter"], 0.0), [p["value"] for p in l["points"]], [p["weight"] for p in l["points"]])) for l in shape.get("limits", []) if l["points"]], default=1.0)
            for key, weight in ((math.floor(place), 1 - place % 1), (math.ceil(place), place % 1)):
                if weight and shape["forms"][key]:
                    total = total + limit * weight * (read(f"deformers/{did}/blendShapes/{n}/forms/{key}") - grid)
        return total

    def rest_lattice(self, warp_id: str) -> np.ndarray:
        """A warp's rest control points in its parent's space."""
        weights = self.rest_weights(self.deformers[warp_id]["geometry"])
        grid = sum(w * self.read(f"deformers/{warp_id}/geometry/cells/{i}/controlPoints") for i, w in weights.items())
        return self._blended(warp_id, grid, lambda path: self.read(f"{path}/controlPoints"))

    # ------------------------------------------------------------ transforms

    def lattice_canvas(self, warp_id: str) -> np.ndarray:
        """A warp's rest control points in canvas px, shape (rows+1, cols+1, 2)."""
        if warp_id not in self._lattice:
            w = self.deformers[warp_id]
            canvas = self.to_canvas(w.get("parent"), self.rest_lattice(warp_id))
            self._lattice[warp_id] = canvas.reshape(w["rows"] + 1, w["columns"] + 1, 2)
        return self._lattice[warp_id]

    def rotation_world(self, rid: str) -> tuple[np.ndarray, np.ndarray, float]:
        """A rotation deformer's rest world transform as (origin, 2×2 matrix, accumulated scale), following
        the runtime: world angle = own angle − the angle the parent imposes at the origin (probed along −y),
        scale = own scale × the parent's accumulated scale."""
        if rid in self._rotation:
            return self._rotation[rid]
        d = self.deformers[rid]
        pivot = lambda form: np.array([form.get("originX", 0.0), form.get("originY", 0.0), form.get("angle", 0.0), form.get("scale", 1.0)])
        grid = sum(w * pivot(d["geometry"]["cells"][i]) for i, w in self.rest_weights(d["geometry"]).items())
        cell = dict(zip(("originX", "originY", "angle", "scale"), self._blended(rid, grid, lambda path: pivot(self.at(path)))))
        parent = d.get("parent")
        local = np.array([[cell["originX"], cell["originY"]]])
        origin = self.to_canvas(parent, local)[0]
        scale = self.acc_scale(parent) * cell.get("scale", 1.0)
        inherited = 0.0
        if parent is not None:
            disp = -10.0 if self.deformers[parent]["kind"] == "rotation" else -0.1
            probe = self.to_canvas(parent, local + [0.0, disp])[0] - origin
            inherited = math.atan2(disp, 0.0) - math.atan2(probe[1], probe[0])
            inherited = (inherited + math.pi) % (2 * math.pi) - math.pi
        a = math.radians(d.get("baseAngle", 0.0) + cell.get("angle", 0.0)) - inherited
        rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]]) * scale
        self._rotation[rid] = origin, rot, scale
        return self._rotation[rid]

    def acc_scale(self, did: str | None) -> float:
        if did is None:
            return 1.0
        d = self.deformers[did]
        if d["kind"] == "warp":
            return self.acc_scale(d.get("parent"))
        return self.rotation_world(did)[2]

    def to_canvas(self, parent: str | None, pts: np.ndarray) -> np.ndarray:
        """Points in `parent`'s local space (rest pose) -> canvas px."""
        pts = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
        if parent is None:
            return pts.copy()
        if self.deformers[parent]["kind"] == "rotation":
            origin, rot, _ = self.rotation_world(parent)
            return origin + pts @ rot.T
        return _bilinear(self.lattice_canvas(parent), pts, self.deformers[parent].get("isQuadTransform", True))

    def from_canvas(self, parent: str | None, pts: np.ndarray) -> np.ndarray:
        """Canvas px -> `parent`'s local space (rest pose)."""
        pts = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
        if parent is None:
            return pts.copy()
        if self.deformers[parent]["kind"] == "rotation":
            origin, rot, _ = self.rotation_world(parent)
            return (pts - origin) @ np.linalg.inv(rot).T
        return _bilinear_inverse(self.lattice_canvas(parent), pts, self.deformers[parent].get("isQuadTransform", True))

    def drawable_canvas(self, did: str) -> np.ndarray:
        return self.read(f"drawables/{did}/mesh/canvasPositions").reshape(-1, 2)


def _bilinear(lat: np.ndarray, uv: np.ndarray, quad: bool = True) -> np.ndarray:
    """The runtime's lattice map. Inside: bilinear per cell for quad-transform warps, two triangles per cell otherwise.
    Outside: one ring of large triangulated cells reaching to -2 and 3, whose outer points lie on the affine map of the
    lattice's four corners, and that map itself beyond them."""
    rows, cols = lat.shape[0] - 1, lat.shape[1] - 1
    uv = np.asarray(uv, dtype=np.float64)
    down, across = lat[-1, -1] - lat[0, 0], lat[0, -1] - lat[-1, 0]
    du, dv = (down + across) / 2, (down - across) / 2
    origin = (lat[0, 0] + lat[0, -1] + lat[-1, 0] + lat[-1, -1]) / 4 - down / 2
    out = origin + uv[:, :1] * du + uv[:, 1:] * dv
    near = ((uv > -2) & (uv < 3)).all(1)
    ku, kv = (np.array([-2.0, *(np.arange(n + 1) / n), 3.0]) for n in (cols, rows))
    points = origin + ku[None, :, None] * du + kv[:, None, None] * dv
    points[1:-1, 1:-1] = lat
    u, v = uv[near].T
    c, r = (np.clip(np.searchsorted(k, x, side="right") - 1, 0, len(k) - 2) for k, x in ((ku, u), (kv, v)))
    fx, fy = ((u - ku[c]) / (ku[c + 1] - ku[c]))[:, None], ((v - kv[r]) / (kv[r + 1] - kv[r]))[:, None]
    p00, p01, p10, p11 = points[r, c], points[r, c + 1], points[r + 1, c], points[r + 1, c + 1]
    flat = np.where(fx + fy <= 1, p00 * (1 - fx - fy) + p01 * fx + p10 * fy, p10 * (1 - fx) + p11 * (fx + fy - 1) + p01 * (1 - fy))
    if quad:
        inside = ((uv[near] >= 0) & (uv[near] < 1)).all(1)[:, None]
        flat = np.where(inside, (p00 * (1 - fx) + p01 * fx) * (1 - fy) + (p10 * (1 - fx) + p11 * fx) * fy, flat)
    out[near] = flat
    return out


def _bilinear_inverse(lat: np.ndarray, pts: np.ndarray, quad: bool = True) -> np.ndarray:
    """Newton inversion of the lattice map, started from the affine fit of the lattice. Each point keeps its best
    estimate, so a folded lattice gives a near miss instead of a wild value."""
    rows, cols = lat.shape[0] - 1, lat.shape[1] - 1
    uv_grid = np.stack(np.meshgrid(np.linspace(0, 1, cols + 1), np.linspace(0, 1, rows + 1)), axis=-1).reshape(-1, 2)
    fit, *_ = np.linalg.lstsq(np.hstack([lat.reshape(-1, 2), np.ones((len(uv_grid), 1))]), uv_grid, rcond=None)
    uv = np.hstack([pts, np.ones((len(pts), 1))]) @ fit
    best, error = uv.copy(), np.full(len(pts), np.inf)
    for _ in range(24):
        base = _bilinear(lat, uv, quad)
        miss = base - pts
        size = np.abs(miss).max(1)
        better = size < error
        best[better], error[better] = uv[better], size[better]
        if (error < 1e-7).all():
            break
        h = 1e-5
        jacobian = np.stack([(_bilinear(lat, uv + [h, 0], quad) - base) / h, (_bilinear(lat, uv + [0, h], quad) - base) / h], axis=-1)
        uv = uv - np.clip((np.linalg.pinv(jacobian) @ miss[:, :, None])[:, :, 0], -1, 1)
    return best


# ---------------------------------------------------------------- curves


def curve_fn(points: list[list[float]]) -> Callable[[np.ndarray], np.ndarray]:
    """y(x) through points (sorted by x), linear between, held flat beyond the ends."""
    p = np.asarray(sorted(points), dtype=np.float64)
    return lambda x: np.interp(x, p[:, 0], p[:, 1])


def art_edge(project: Path, character: str, layer: str, side: str = "bottom", step: int = 4, alpha: int = 128,
             x_range: list[float] | None = None) -> list[list[float]]:
    """An edge of an art layer as canvas-px points (x, y): per column, the lowest ("bottom") or highest
    ("top") pixel with alpha >= `alpha`. Use it to get a lid line, a lash's lower edge, a lip line."""
    layers = json.loads((Path(project) / "art" / character / "layers.json").read_text(encoding="utf-8"))
    items = layers["layers"] if isinstance(layers, dict) else layers
    item = next(l for l in items if l["name"] == layer)
    x0, y0, w, h = item["bounds"]
    a = np.asarray(Image.open(Path(project) / "art" / character / item["png"]).convert("RGBA"))[..., 3]
    pts = []
    for cx in range(0, a.shape[1], step):
        col = np.nonzero(a[:, cx] >= alpha)[0]
        if len(col):
            x = x0 + cx + 0.5
            if x_range and not (x_range[0] <= x <= x_range[1]):
                continue
            pts.append([x, y0 + (col.max() + 1 if side == "bottom" else col.min())])
    return pts


def mesh_edge(rig: Rig, drawable: str, side: str = "bottom", x_range: list[float] | None = None) -> list[list[float]]:
    """The lower ("bottom") or upper ("top") outline of a drawable's rest mesh as canvas-px points sorted
    by x: its boundary vertices (on edges used by one triangle) on that side of the line joining the
    leftmost and rightmost ones. Meshes hug their art's alpha contour, so this is the art edge to within a
    few px, and it works on imported models that have no art layers. Fit it (fit_curve) before using it
    as a curve."""
    did = rig.drawable_id(drawable)
    v = rig.drawable_canvas(did)
    tri = rig.read(f"drawables/{did}/mesh/indices").astype(int).reshape(-1, 3)
    count: dict[tuple[int, int], int] = {}
    for a, b, c in tri:
        for e in ((a, b), (b, c), (c, a)):
            k = (min(e), max(e))
            count[k] = count.get(k, 0) + 1
    boundary = sorted({i for e, n in count.items() if n == 1 for i in e})
    pts = v[boundary]
    left, right = pts[np.argmin(pts[:, 0])], pts[np.argmax(pts[:, 0])]
    t = (pts[:, 0] - left[0]) / max(1e-6, right[0] - left[0])
    chord = left[1] + t * (right[1] - left[1])
    keep = pts[:, 1] >= chord - 1e-6 if side == "bottom" else pts[:, 1] <= chord + 1e-6
    out = pts[keep]
    if x_range:
        out = out[(out[:, 0] >= x_range[0]) & (out[:, 0] <= x_range[1])]
    out = out[np.argsort(out[:, 0])]
    return [[float(x), float(y)] for x, y in out]


def fit_curve(points: list[list[float]], degree: int = 2, x_range: list[float] | None = None, samples: int = 32) -> list[list[float]]:
    """A smooth polynomial fit through edge points (raw edges are jagged; a lid line is a low-order curve),
    sampled over `x_range` (default: the points' span) and held flat beyond it by curve_fn."""
    p = np.asarray(points, dtype=np.float64)
    c = np.polyfit(p[:, 0], p[:, 1], degree)
    x0, x1 = x_range or [float(p[:, 0].min()), float(p[:, 0].max())]
    xs = np.linspace(x0, x1, samples)
    return [[float(x), float(np.polyval(c, x))] for x in xs]


# ---------------------------------------------------------------- mesh keyforms


def _shape(op: dict, xy: np.ndarray) -> np.ndarray:
    """Target canvas positions of vertices `xy` for one operation."""
    x, y = xy[:, 0], xy[:, 1]
    kind = op["type"]
    if kind == "translate":
        return xy + [op.get("dx", 0.0), op.get("dy", 0.0)]
    if kind == "shift_curve":  # move each column by to(x) - from(x): a lash keeps its thickness and follows the new curve
        f, t = curve_fn(op["from"]), curve_fn(op["to"])
        return np.column_stack([x, y + (t(x) - f(x)) * op.get("weight", 1.0)])
    if kind == "squash":  # y -> C(x) + (y - C(x)) * factor: collapse onto a curve (closed lid line, closed lips)
        c = curve_fn(op["curve"])(x)
        k = op.get("factor", 0.0)
        out = np.column_stack([x, c + (y - c) * k])
        if "sx" in op:  # optional horizontal scale about the curve's centre
            cx = op.get("cx", float(np.mean(x)))
            out[:, 0] = cx + (x - cx) * op["sx"]
        return out
    if kind == "scale":
        cx, cy = op["center"]
        return np.column_stack([cx + (x - cx) * op.get("sx", 1.0), cy + (y - cy) * op.get("sy", 1.0)])
    if kind == "bend":  # rotate about the root by angle * t^power, t = position along root→tip
        rx, ry = op["root"]
        tx, ty = op["tip"]
        axis = np.array([tx - rx, ty - ry])
        length = float(np.linalg.norm(axis)) or 1.0
        t = np.clip(((xy - [rx, ry]) @ axis) / length**2, 0.0, 1.0) ** op.get("power", 1.5)
        a = np.radians(op["angle"]) * t
        dx, dy = x - rx, y - ry
        return np.column_stack([rx + dx * np.cos(a) - dy * np.sin(a), ry + dx * np.sin(a) + dy * np.cos(a)])
    if kind in ("remap_x", "remap_y"):  # piecewise-linear remap of one coordinate: [[from, to], ...] (close a gap, stretch a span)
        m = np.asarray(sorted(op["map"]), dtype=np.float64)
        out = xy.copy()
        i = 0 if kind == "remap_x" else 1
        out[:, i] = np.interp(xy[:, i], m[:, 0], m[:, 1], left=None, right=None) + np.where(
            xy[:, i] < m[0, 0], m[0, 1] - m[0, 0], np.where(xy[:, i] > m[-1, 0], m[-1, 1] - m[-1, 0], 0.0))
        return out
    if kind == "jaw":  # drop everything below y0 by dy, eased in over y0..y1 (a jaw opening under the mouth)
        t = np.clip((y - op["y0"]) / max(1e-6, op["y1"] - op["y0"]), 0.0, 1.0)
        return np.column_stack([x, y + op["dy"] * t * t * (3 - 2 * t)])
    raise ForgeError(f"unknown mesh op {kind!r}", "bad-operation")


def _coordinate(geometry: dict, cell: dict) -> dict[str, float]:
    return {axis["parameter"]: axis["keys"][k] for axis, k in zip(geometry["axes"], cell["coordinate"])}


def _shape_path(rig: Rig, did: str, cell: int) -> str:
    return f"drawables/{did}/geometry/cells/{cell}/positionDeltas" if did in rig.drawables else f"deformers/{did}/geometry/cells/{cell}/controlPoints"


def keyforms(rig: Rig, targets: list[str], entries: list[dict], add: bool = False) -> None:
    """Shapes of drawables or warps at their keys. `entries`: [{"at": {parameter: key, ...}, "ops": [...]}]; a cell takes
    the ops of every entry whose "at" it matches. The ops start from the rest shape and cells no entry matches become the
    rest shape, or with `add` they start from the cell's present shape and other cells keep theirs."""
    for did in map(rig.find, targets):
        item = rig.drawables.get(did) or rig.deformers[did]
        if item.get("kind") == "rotation":
            raise ForgeError(f"{did} is a rotation deformer: its cells hold originX, originY, angle and scale", "bad-operation", "use the operation 'set' on them")
        geometry = item.get("geometry") or {}
        axes = {a["parameter"]: a["keys"] for a in geometry.get("axes", [])}
        if not axes:
            raise ForgeError(f"{did} is bound to no parameter", "not-bound", "bind it first; to change the rest shape of a drawable use the operation 'shape'")
        for entry in entries:
            for parameter, value in entry.get("at", {}).items():
                if not any(abs(k - value) < 1e-6 for k in axes.get(parameter, [])):
                    raise ForgeError(f"{did} has no key {value} on {parameter}; its keys: {axes}", "no-such-key", "add it first with the operation 'add_key'")
        drawable = did in rig.drawables
        parent = item.get("parentDeformer") if drawable else item.get("parent")
        rest = rig.from_canvas(parent, rig.drawable_canvas(did)) if drawable else rig.rest_lattice(did)
        for i, cell in enumerate(geometry["cells"]):
            at = _coordinate(geometry, cell)
            ops = [op for e in entries if all(p in at and abs(at[p] - v) < 1e-6 for p, v in e.get("at", {}).items()) for op in e["ops"]]
            path = _shape_path(rig, did, i)
            if add and not ops:
                continue
            start = (rest + rig.read(path) if drawable else rig.read(path)) if add else rest
            shape = start
            if ops:
                before = after = rig.to_canvas(parent, start)
                for op in ops:
                    after = _shape(op, after)
                shape = start + rig.from_canvas(parent, after) - rig.from_canvas(parent, before)
            rig.write(path, shape - rest if drawable else shape)


def reshape(rig: Rig, targets: list[str], ops: list[dict]) -> None:
    """Changes the rest shape of drawables; their keyforms stay as the same offsets from it."""
    for did in map(rig.drawable_id, targets):
        parent = rig.drawables[did].get("parentDeformer")
        before = after = rig.drawable_canvas(did)
        for op in ops:
            after = _shape(op, after)
        local = rig.read(f"drawables/{did}/mesh/localPositions")
        rig.write(f"drawables/{did}/mesh/localPositions", local + rig.from_canvas(parent, after) - rig.from_canvas(parent, before))
        rig.write(f"drawables/{did}/mesh/canvasPositions", after)


def amplify(rig: Rig, parameter: str, factor: float, targets: list[str] | None = None) -> list[str]:
    """Scales how far a parameter moves things: each keyform's distance from the shape at the parameter's default."""
    default = next((p["default"] for p in rig.pj["parameters"] if p["id"] == parameter), None)
    if default is None:
        raise ForgeError(f"no parameter {parameter!r}", "unknown-parameter", "forge rig PROJECT lists them")
    changed = []
    for did in map(rig.find, targets) if targets else [*rig.deformers, *rig.drawables]:
        item = rig.drawables.get(did) or rig.deformers[did]
        geometry = item.get("geometry") or {}
        axis = next((i for i, a in enumerate(geometry.get("axes", [])) if a["parameter"] == parameter), None)
        if axis is None:
            if targets:
                raise ForgeError(f"{did} is not bound to {parameter}", "not-bound", f"forge rig PROJECT {parameter} lists what is")
            continue
        fields = ("originX", "originY", "angle", "scale")
        rotation = item.get("kind") == "rotation"
        read = lambda i: np.array([geometry["cells"][i][f] for f in fields]) if rotation else rig.read(_shape_path(rig, did, i))
        old = [read(i) for i in range(len(geometry["cells"]))]
        index = {tuple(c["coordinate"]): i for i, c in enumerate(geometry["cells"])}
        keys = geometry["axes"][axis]["keys"]
        place = float(np.interp(default, keys, range(len(keys))))
        low, high = math.floor(place), math.ceil(place)
        for i, cell in enumerate(geometry["cells"]):
            at = lambda k: old[index[(*cell["coordinate"][:axis], k, *cell["coordinate"][axis + 1:])]]
            base = at(low) + (at(high) - at(low)) * (place - low)
            new = base + (old[i] - base) * factor
            if rotation:
                cell.update(zip(fields, map(float, new)))
            else:
                rig.write(_shape_path(rig, did, i), new)
        changed.append(did)
    if not changed:
        raise ForgeError(f"nothing is bound to {parameter}", "not-bound")
    return changed


# ---------------------------------------------------------------- head turn


def head_turn(rig: Rig, regions: list[dict], center: list[float], radius: list[float], angle_x: float = 15.0,
              angle_y: float = 4.0, parameter_x: str = "ParamAngleX", parameter_y: str = "ParamAngleY") -> dict:
    """Per-region perspective turn. Each region is {"warp": id, "depth": d, "curvature": c}: a warp already
    bound to AngleX × AngleY (keys min/0/max). Its lattice points are placed on a head ellipsoid (centre,
    radii in canvas px) at depth z = rx · (d + c · (s − 1)), s = the ellipsoid surface height at the point
    (c = 1 makes a curved surface: the outline barely moves and compresses, the middle moves most; c = 0 a
    flat layer at depth d). Turning by θx = angle_x · AngleX/30 about the vertical axis and θy = angle_y ·
    AngleY/30 about the horizontal one: x' = cx + (x−cx)·cosθx + z·sinθx, y' = cy + (y−cy)·cosθy − z·sinθy.
    Depths to start from: nose 1.75, mouth 1.5, near eye 1.5, far eye 1.25, front hair 1.25, face 1 (curvature 1),
    ears and side locks 0.5, back hair 0, long tails −1. Writes all cells of each warp; the warp must have no other axes."""
    cx, cy = center
    rx, ry = radius
    out = []
    for region in regions:
        wid = rig.find(region["warp"])
        w = rig.deformers[wid]
        g = w["geometry"]
        names = [a["parameter"] for a in g["axes"]]
        if sorted(names) != sorted([parameter_x, parameter_y]):
            raise ForgeError(f"{wid}: bind exactly {parameter_x} and {parameter_y} first (has {names})", "bad-operation")
        lat = rig.lattice_canvas(wid).reshape(-1, 2)
        nx, ny = (lat[:, 0] - cx) / rx, (lat[:, 1] - cy) / ry
        s = np.sqrt(np.clip(1 - nx**2 - ny**2, 0.0, 1.0))
        z = rx * (region.get("depth", 1.0) + region.get("curvature", 0.0) * (s - 1))
        parent = w.get("parent")
        for i, cell in enumerate(g["cells"]):
            coord = {g["axes"][a]["parameter"]: g["axes"][a]["keys"][k] for a, k in enumerate(cell["coordinate"])}
            tx = math.radians(angle_x * coord[parameter_x] / 30)
            ty = math.radians(angle_y * coord[parameter_y] / 30)
            x = cx + (lat[:, 0] - cx) * math.cos(tx) + z * math.sin(tx)
            y = cy + (lat[:, 1] - cy) * math.cos(ty) - z * math.sin(ty)
            rig.write(f"deformers/{wid}/geometry/cells/{i}/controlPoints", rig.from_canvas(parent, np.column_stack([x, y])))
        out.append(wid)
    return {"turned": out}


# ---------------------------------------------------------------- new layers


def _grid_mesh(alpha: np.ndarray, cell: int, threshold: int = 4) -> tuple[np.ndarray, np.ndarray]:
    """A grid mesh over the non-transparent pixels: (vertices in image px, triangle indices). A cell is kept
    when any pixel in it or its 8 neighbours is visible, so antialiased edges stay inside the mesh."""
    h, w = alpha.shape
    rows, cols = -(-h // cell), -(-w // cell)
    occ = np.zeros((rows, cols), bool)
    for r in range(rows):
        for c in range(cols):
            occ[r, c] = (alpha[r * cell:(r + 1) * cell, c * cell:(c + 1) * cell] > threshold).any()
    grown = occ.copy()
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            grown |= np.roll(np.roll(occ, dr, 0), dc, 1) & True
    vid: dict[tuple[int, int], int] = {}
    verts: list[tuple[float, float]] = []
    tris: list[int] = []

    def v(r: int, c: int) -> int:
        if (r, c) not in vid:
            vid[(r, c)] = len(verts)
            verts.append((min(c * cell, w), min(r * cell, h)))
        return vid[(r, c)]

    for r in range(rows):
        for c in range(cols):
            if grown[r, c]:
                a, b, d, e = v(r, c), v(r, c + 1), v(r + 1, c), v(r + 1, c + 1)
                tris += [a, b, d, b, e, d]
    return np.array(verts, float), np.array(tris, int)


def add_layers(rig: Rig, layers: list[dict], page_size: int = 4096, gutter: int = 4) -> dict:
    """Add new drawables to an existing puppet from PNG files (pixels copied as they are, never altered).
    Each layer: {"png", "name", "at": [x, y] canvas px of the PNG's top-left, "parent": deformer id or null,
    "part": part id, "drawOrder", "like": drawable whose opacity/colour channels, culling and blend are
    copied (optional), "id" (optional), "cell": mesh grid px (default 24)}. The PNGs are shelf-packed into
    new texture pages. Returns the new ids."""
    project = rig.project
    tex_index = project / "puppet" / "textures" / "index.json"
    tex = json.loads(tex_index.read_text(encoding="utf-8"))
    pages = tex["renderPages"]["pages"]
    images = [(spec, Image.open(spec["png"]).convert("RGBA")) for spec in layers]
    # shelf packing, tallest first
    order = sorted(range(len(images)), key=lambda i: -images[i][1].height)
    placed: dict[int, tuple[int, int, int]] = {}
    page_imgs: list[Image.Image] = []
    x = y = shelf = 0
    for i in order:
        im = images[i][1]
        if im.width + 2 * gutter > page_size or im.height + 2 * gutter > page_size:
            raise ForgeError(f"{images[i][0]['name']}: larger than a texture page", "bad-operation")
        if not page_imgs or x + im.width + 2 * gutter > page_size:
            x, y, shelf = 0, y + shelf, 0
        if not page_imgs or y + im.height + 2 * gutter > page_size:
            page_imgs.append(Image.new("RGBA", (page_size, page_size), (0, 0, 0, 0)))
            x = y = shelf = 0
        page_imgs[-1].paste(im, (x + gutter, y + gutter))
        placed[i] = (len(pages) + len(page_imgs) - 1, x + gutter, y + gutter)
        x += im.width + 2 * gutter
        shelf = max(shelf, im.height + 2 * gutter)
    for k, im in enumerate(page_imgs):
        path = f"textures/page-{len(pages)}.png"
        im.save(project / "puppet" / path)
        pages.append({"width": page_size, "height": page_size, "path": path})

    existing = {d["id"] for d in rig.pj["drawables"]}
    parts = {p["id"]: p for p in rig.pj["parts"]}
    out = []
    for i, (spec, im) in enumerate(images):
        page, px, py = placed[i]
        alpha = np.asarray(im)[:, :, 3]
        verts, tris = _grid_mesh(alpha, int(spec.get("cell", 24)))
        canvas = verts + np.asarray(spec["at"], float)
        uvs = np.column_stack([(verts[:, 0] + px) / page_size, (verts[:, 1] + py) / page_size])
        parent = spec.get("parent")
        local = rig.from_canvas(parent, canvas)
        did = spec.get("id") or f"Forge_{spec['name']}"
        n = 1
        while did in existing:
            n += 1
            did = f"{spec.get('id') or 'Forge_' + spec['name']}_{n}"
        existing.add(did)
        d: dict = {"id": did, "name": spec["name"], "parentDeformer": parent, "drawOrder": float(spec["drawOrder"]),
                   "texturePage": page}
        if parent is None:
            d.pop("parentDeformer")
        like = rig.drawables[rig.drawable_id(spec["like"])] if spec.get("like") else None
        if like:
            for k in ("channels", "culling", "blendMode"):
                if k in like:
                    d[k] = json.loads(json.dumps(like[k]))
        d["mesh"] = {
            "canvasPositions": rig.append(canvas, "float32"),
            "localPositions": rig.append(local, "float32"),
            "uvs": rig.append(uvs, "float32"),
            "indices": rig.append(tris, "int32"),
        }
        d["geometry"] = {"axes": [], "cells": [{"coordinate": [], "positionDeltas": rig.append(np.zeros_like(canvas), "float32")}]}
        rig.pj["drawables"].append(d)
        parts[spec["part"]].setdefault("children", []).append({"drawable": did})
        tex["renderPages"]["drawablePages"][did] = page
        out.append({"id": did, "name": spec["name"], "vertices": len(verts), "triangles": len(tris) // 3, "page": page})
    tex_index.write_text(json.dumps(tex, indent="\t", ensure_ascii=False), encoding="utf-8")
    return {"added": out}
