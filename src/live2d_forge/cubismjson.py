"""Checks and fixes the bookkeeping of hand-written Cubism JSON (motion3, physics3, exp3, pose3).

The runtimes size their buffers from the Meta counts, so a wrong count is a crash or a refused load.
Fixing recomputes counts only; it never changes curves, physics or expression values.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _segment_counts(segments: list[float]) -> tuple[int, int, bool]:
    """(segments, points, has_bezier) of one motion3 curve's flat Segments array."""
    if len(segments) < 2:
        return 0, 0, False
    index, count, points, bezier = 2, 0, 1, False
    while index < len(segments):
        kind = int(segments[index])
        if kind == 1:
            index += 7
            points += 3
            bezier = True
        elif kind in (0, 2, 3):
            index += 3
            points += 1
        else:
            raise ValueError(f"unknown segment type {kind} at {index}")
        count += 1
    if index != len(segments):
        raise ValueError("Segments length does not match its segment types")
    return count, points, bezier


def check_motion(data: dict, parameters: set[str], parts: set[str]) -> tuple[dict, list[str]]:
    problems: list[str] = []
    curves = data.get("Curves", [])
    total_segments = total_points = 0
    for curve in curves:
        try:
            segments, points, _ = _segment_counts(curve.get("Segments", []))
        except ValueError as error:
            problems.append(f"curve {curve.get('Id')}: {error}")
            continue
        total_segments += segments
        total_points += points
        target, identifier = curve.get("Target"), curve.get("Id")
        if target == "Parameter" and parameters and identifier not in parameters:
            problems.append(f"curve targets unknown parameter {identifier}")
        if target == "PartOpacity" and parts and identifier not in parts:
            problems.append(f"curve targets unknown part {identifier}")
    meta = dict(data.get("Meta", {}))
    meta.update({"CurveCount": len(curves), "TotalSegmentCount": total_segments, "TotalPointCount": total_points})
    meta.setdefault("Fps", 30.0)
    meta.setdefault("Loop", False)
    meta.setdefault("AreBeziersRestricted", True)
    meta["UserDataCount"] = len(data.get("UserData", []))
    meta["TotalUserDataSize"] = sum(len(item.get("Value", "")) for item in data.get("UserData", []))
    return meta, problems


def check_physics(data: dict, parameters: set[str]) -> tuple[dict, list[str]]:
    problems: list[str] = []
    settings = data.get("PhysicsSettings", [])
    inputs = sum(len(s.get("Input", [])) for s in settings)
    outputs = sum(len(s.get("Output", [])) for s in settings)
    vertices = sum(len(s.get("Vertices", [])) for s in settings)
    for setting in settings:
        count = len(setting.get("Vertices", []))
        for item in setting.get("Input", []):
            identifier = item.get("Source", {}).get("Id")
            if parameters and identifier not in parameters:
                problems.append(f"{setting.get('Id')}: input from unknown parameter {identifier}")
        for item in setting.get("Output", []):
            identifier = item.get("Destination", {}).get("Id")
            if parameters and identifier not in parameters:
                problems.append(f"{setting.get('Id')}: output to unknown parameter {identifier}")
            if not 0 <= item.get("VertexIndex", 0) < count:
                problems.append(f"{setting.get('Id')}: output VertexIndex {item.get('VertexIndex')} outside its {count} vertices")
        if count < 2:
            problems.append(f"{setting.get('Id')}: a pendulum needs at least 2 vertices")
    meta = dict(data.get("Meta", {}))
    meta.update({"PhysicsSettingCount": len(settings), "TotalInputCount": inputs, "TotalOutputCount": outputs, "VertexCount": vertices})
    meta.setdefault("EffectiveForces", {"Gravity": {"X": 0, "Y": -1}, "Wind": {"X": 0, "Y": 0}})
    meta["PhysicsDictionary"] = [{"Id": s.get("Id"), "Name": next((d.get("Name") for d in data.get("Meta", {}).get("PhysicsDictionary", []) if d.get("Id") == s.get("Id")), s.get("Id"))} for s in settings]
    return meta, problems


def check_expression(data: dict, parameters: set[str]) -> list[str]:
    problems = []
    for item in data.get("Parameters", []):
        if parameters and item.get("Id") not in parameters:
            problems.append(f"expression sets unknown parameter {item.get('Id')}")
        if item.get("Blend", "Add") not in ("Add", "Multiply", "Overwrite"):
            problems.append(f"{item.get('Id')}: Blend must be Add, Multiply or Overwrite")
    return problems


def _counts(meta: dict | None) -> dict[str, Any]:
    return {k: v for k, v in (meta or {}).items() if k.endswith("Count") or k in ("TotalUserDataSize",)}


def check_manifest(manifest_path: Path, parameters: set[str], parts: set[str], fix: bool = False) -> dict[str, Any]:
    """Checks every physics3, exp3 and motion3 the model3.json references. Per file: problems, the correct value of
    each wrong Meta count, and with `fix` whether the file was rewritten with them."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    references = manifest.get("FileReferences", {})
    report: dict[str, Any] = {}

    def handle(relative: str, kind: str) -> None:
        path = manifest_path.parent / relative
        if not path.is_file():
            report[relative] = {"problems": ["file missing"], "missing": True}
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except ValueError as error:
            report[relative] = {"problems": [f"not valid JSON: {error}"]}
            return
        if kind == "expression":
            report[relative] = {"problems": check_expression(data, parameters)}
            return
        meta, problems = check_motion(data, parameters, parts) if kind == "motion" else check_physics(data, parameters)
        have = _counts(data.get("Meta"))
        entry: dict[str, Any] = {"problems": problems, "wrongCounts": {k: v for k, v in _counts(meta).items() if have.get(k, 0) != v}}
        if fix:
            entry["metaFixed"] = meta != data.get("Meta")
            if entry["metaFixed"]:
                data["Meta"] = meta
                path.write_text(json.dumps(data, ensure_ascii=False, indent="\t"), encoding="utf-8")
        report[relative] = entry

    if references.get("Physics"):
        handle(references["Physics"], "physics")
    for expression in references.get("Expressions", []):
        handle(expression["File"], "expression")
    for group in references.get("Motions", {}).values():
        for motion in group:
            handle(motion["File"], "motion")
    for group in manifest.get("Groups", []):
        for identifier in group.get("Ids", []):
            if identifier not in parameters:
                report.setdefault(manifest_path.name, {"problems": []})["problems"].append(f"group {group.get('Name')} names unknown parameter {identifier}")
    return report


def check_project(project: Path, fix: bool) -> dict[str, Any]:
    """check_manifest for a Forge project, whose puppet knows the ids before anything is built."""
    puppet = json.loads((project / "puppet" / "model" / "puppet.json").read_text(encoding="utf-8"))
    manifest_path = next(iter(sorted((project / "cubism").glob("*.model3.json"))), None)
    if manifest_path is None:
        return {"error": "no cubism/*.model3.json"}
    return check_manifest(manifest_path, {p["id"] for p in puppet.get("parameters", [])}, {p["id"] for p in puppet.get("parts", [])}, fix)


def sample_motion(data: dict, fps: float, count: int) -> list[dict[str, float]]:
    """The parameter curves of a motion3 as `count` frames of values."""
    frames: list[dict[str, float]] = [{} for _ in range(count)]
    for curve in data.get("Curves", []):
        if curve.get("Target") != "Parameter":
            continue
        s = curve["Segments"]
        x0, y0, i, pieces = s[0], s[1], 2, []
        while i < len(s):
            kind, size = int(s[i]), 7 if int(s[i]) == 1 else 3
            points = s[i + 1:i + size]
            pieces.append((kind, x0, y0, points))
            x0, y0, i = points[-2], points[-1], i + size
        j = 0
        for f in range(count):
            t = f / fps
            while j < len(pieces) - 1 and pieces[j][3][-2] <= t:
                j += 1
            frames[f][curve["Id"]] = _value(pieces[j], t) if pieces else y0
    return frames


def _value(piece: tuple, t: float) -> float:
    kind, x0, y0, p = piece
    x1, y1 = p[-2], p[-1]
    if t >= x1:
        return y1
    if t <= x0 or kind == 2:  # stepped
        return y0
    if kind == 3:  # inverse stepped
        return y1
    if kind == 0:
        return y0 + (y1 - y0) * ((t - x0) / (x1 - x0))
    bezier = lambda u, a, b, c, d: (1 - u) ** 3 * a + 3 * (1 - u) ** 2 * u * b + 3 * (1 - u) * u * u * c + u ** 3 * d
    low, high = 0.0, 1.0
    for _ in range(30):  # time grows along the curve
        middle = (low + high) / 2
        low, high = (middle, high) if bezier(middle, x0, p[0], p[2], x1) < t else (low, middle)
    return bezier(low, y0, p[1], p[3], y1)
