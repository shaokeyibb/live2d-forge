"""Rig validation and statistics, measured in the official Cubism runtime.

Geometry rules follow PSD2Live's safety checks: non-finite coordinates and zero-area triangles block;
triangles that flip, or collapse below 1% of their rest area, are warnings.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import diagnose


def bound_parameters(project: Path) -> dict[str, list[str]]:
    """Parameter id -> the drawables/deformers whose geometry keys it."""
    puppet = json.loads((project / "puppet" / "model" / "puppet.json").read_text(encoding="utf-8"))
    bound: dict[str, list[str]] = {}
    for entity in puppet.get("drawables", []) + puppet.get("deformers", []):
        for axis in (entity.get("geometry") or {}).get("axes", []):
            bound.setdefault(axis["parameter"], []).append(entity["id"])
    return bound


async def validate(viewer, project: str, parameters: list[str] | None = None, samples: int = 2) -> dict[str, Any]:
    """diagnose.geometry over the parameters a Forge project binds (all of them for any other model)."""
    bound = (Path(project) / "puppet" / "model" / "puppet.json").is_file()
    return await diagnose.geometry(viewer, project, parameters or (sorted(bound_parameters(Path(project))) if bound else None), samples)


def stats(project: Path) -> dict[str, Any]:
    """Structure statistics of a Forge project, comparable across your model and references."""
    puppet = json.loads((project / "puppet" / "model" / "puppet.json").read_text(encoding="utf-8"))
    drawables = puppet.get("drawables", [])
    deformers = puppet.get("deformers", [])
    by_id = {d["id"]: d for d in deformers}

    def depth(entity: dict) -> int:
        level, parent = 0, entity.get("parentDeformer") or entity.get("parent")
        while parent and parent in by_id and level < 64:
            level += 1
            parent = by_id[parent].get("parentDeformer") or by_id[parent].get("parent")
        return level

    vertex_counts = [d["mesh"]["canvasPositions"]["count"] // 2 for d in drawables if d.get("mesh")]
    axes = [len((e.get("geometry") or {}).get("axes", [])) for e in drawables + deformers]
    bound = bound_parameters(project)
    cubism = project / "cubism"
    manifests = sorted(cubism.glob("*.model3.json"))
    physics_groups = 0
    expressions = motions = 0
    if manifests:
        references = json.loads(manifests[0].read_text(encoding="utf-8")).get("FileReferences", {})
        if references.get("Physics") and (cubism / references["Physics"]).is_file():
            physics_groups = len(json.loads((cubism / references["Physics"]).read_text(encoding="utf-8")).get("PhysicsSettings", []))
        expressions = len(references.get("Expressions", []))
        motions = sum(len(group) for group in references.get("Motions", {}).values())
    return {
        "canvas": [puppet.get("canvasWidth"), puppet.get("canvasHeight")],
        "parameters": len(puppet.get("parameters", [])),
        "parametersBound": len(bound),
        "parts": len(puppet.get("parts", [])),
        "drawables": len(drawables),
        "warps": sum(1 for d in deformers if d["kind"] == "warp"),
        "rotations": sum(1 for d in deformers if d["kind"] == "rotation"),
        "maxDeformerDepth": max([depth(e) for e in drawables + deformers], default=0),
        "vertices": {"total": sum(vertex_counts), "mean": round(sum(vertex_counts) / max(1, len(vertex_counts)), 1), "max": max(vertex_counts, default=0)},
        "keyformCells": sum(len((e.get("geometry") or {}).get("cells", [])) for e in drawables + deformers),
        "multiAxisKeyed": sum(1 for a in axes if a >= 2),
        "glues": len(puppet.get("glues", [])),
        "physicsGroups": physics_groups,
        "expressions": expressions,
        "motions": motions,
        "boundParameters": {k: len(v) for k, v in sorted(bound.items())},
    }


BODY_AXES = {"ParamBodyAngleX", "ParamBodyAngleY", "ParamBodyAngleZ", "ParamBreath"}


def structure(project: Path) -> dict[str, Any]:
    """Static checks of the deformer tree against commercial structure (no runtime needed).

    Errors: more than one body skeleton (independent roots that each implement body turn/breath — the
    seams between them open as soon as the body moves). Warnings: deformers bound to no
    parameter (dead levels) and few glues (a rig with limbs and clothes and only a handful of them tears)."""
    puppet = json.loads((project / "puppet" / "model" / "puppet.json").read_text(encoding="utf-8"))
    deformers = puppet.get("deformers", [])
    drawables = puppet.get("drawables", [])
    by_id = {d["id"]: d for d in deformers}
    parent = {e["id"]: (e.get("parentDeformer") or e.get("parent")) for e in deformers + drawables}

    def axes(entity: dict) -> set[str]:
        return {a["parameter"] for a in (entity.get("geometry") or {}).get("axes", [])}

    def ancestors(entity_id: str) -> list[str]:
        out, cur = [], parent.get(entity_id)
        while cur and cur in by_id and len(out) < 64:
            out.append(cur)
            cur = parent.get(cur)
        return out

    under: dict[str, list[str]] = {}
    for d in drawables:
        for a in ancestors(d["id"]):
            under.setdefault(a, []).append(d["id"])

    errors: list[dict] = []
    warnings: list[dict] = []
    body_roots = [d["id"] for d in deformers
                  if axes(d) & BODY_AXES and not any(axes(by_id[a]) & BODY_AXES for a in ancestors(d["id"]))]
    # A root that only follows the body is fine: Hiyori's arm rotations, or the few-mesh props Natori, Mao and
    # Ren key with BodyX/Y/Z. A second root is a second skeleton when it re-implements the torso too (all of
    # BodyX/Y/Z and Breath) or carries a tenth of the model.
    below: dict[str, set[str]] = {}
    for d in deformers:
        for a in [d["id"]] + ancestors(d["id"]):
            below.setdefault(a, set()).update(axes(d) & BODY_AXES)
    main = max(body_roots, key=lambda r: len(under.get(r, [])), default=None)
    skeletons = [r for r in body_roots if r == main or below.get(r, set()) >= BODY_AXES
                 or len(under.get(r, [])) >= max(10, len(drawables) // 10)]
    if len(skeletons) > 1:
        errors.append({"problem": "parallel body skeletons",
                       "roots": {r: {"drawables": len(under.get(r, [])), "bodyAxes": sorted(below[r])} for r in skeletons},
                       "fix": "one body tree (Body XY → Z → Breath → upper body → neck → head); hang legs, clothes and every outfit on it"})
    for d in deformers:
        if not axes(d):
            warnings.append({"deformer": d["id"], "problem": "bound to no parameter (dead level)"})
    glues = len(puppet.get("glues", []))
    if glues < 30:
        warnings.append({"problem": f"only {glues} glues", "fix": "weld every seam that bends (shoulder, elbow, sleeve↔arm, neck, lock pieces)"})
    return {"bodyRoots": body_roots, "errors": errors, "warnings": warnings, "ok": not errors}
