"""Forge projects: a model unpacked into files that can be edited, and packed into a model again.

    puppet/   parameters, parts, deformers, drawables, textures (UMA, https://docs.umamo.org/format/UMA.md)
    cubism/   model3, physics3, exp3, motion3, pose3, vtube.json: plain Cubism JSON, edit it directly
    art/      layers of a PSD or KRA file, or of a character being made
    build/    what `pack` writes
"""

from __future__ import annotations

import json
import shutil
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from . import core, cubismjson, rigcheck, rigkit
from .errors import ForgeError
from .model import resolve_model3

# Files VTube Studio and people keep next to a model that its model3.json does not name.
EXTRA = (".exp3.json", ".motion3.json", ".vtube.json", ".png", ".jpg", ".jpeg", ".wav", ".mp3", ".ogg", ".txt", ".md")


def _empty(folder: Path) -> Path:
    folder = folder.expanduser().resolve()
    if folder.is_dir() and any(folder.iterdir()):
        raise ForgeError(f"{folder} is not empty", "folder-not-empty", "choose a new folder, or remove that one if nothing in it is needed")
    return folder


def project_dir(project: str | Path) -> Path:
    path = Path(project).expanduser().resolve()
    if not (path / "puppet").is_dir():
        raise ForgeError(f"{path} is not a Forge project with a puppet", "not-a-project", "forge unpack MODEL -o PROJECT makes one")
    return path


def unpack(source: str, out: str) -> dict[str, Any]:
    """moc3, model3.json or cmo3 -> an editable project; PSD or KRA -> its layers under art/."""
    path = Path(source).expanduser().resolve()
    if path.suffix.lower() == ".clip":
        raise ForgeError("CLIP STUDIO files are not supported", "unsupported-format", "export it as PSD")
    if path.is_dir() or path.suffix.lower() in (".json", ".moc3"):
        path = resolve_model3(path) if path.is_dir() or path.suffix.lower() == ".json" else path
    if not path.is_file():
        raise ForgeError(f"no such file: {path}", "file-not-found")
    project = _empty(Path(out))
    result = core.call("import", model=str(path), project=str(project))
    if path.name.endswith(".model3.json"):
        refs = json.loads(path.read_text(encoding="utf-8-sig")).get("FileReferences", {})
        named = {(path.parent / t).resolve() for t in refs.get("Textures", [])}
        extra = []
        for file in sorted([*path.parent.glob("*"), *path.parent.glob("*/*")]):
            target = project / "cubism" / file.relative_to(path.parent)
            if file.is_file() and file.name.lower().endswith(EXTRA) and file.resolve() not in named and not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, target)
                extra.append(str(file.relative_to(path.parent)))
        # The build is named after the moc3; keep the name the model was loaded by.
        (project / "forge.json").write_text(json.dumps({"model3": path.name, "extra": extra}, ensure_ascii=False, indent=1), encoding="utf-8")
        result["alsoCopied"] = len(extra)
    result["copiedSidecars"] = len(result.get("copiedSidecars", []))
    return result


def pack(project: str, out: str | None = None, target: str | None = None, cmo3: bool = False, hidden: bool = False) -> dict[str, Any]:
    """Compiles a project into build/, or a copy of it in `out`. Wrong Meta counts in the Cubism JSON are corrected first."""
    root = project_dir(project)
    destination = _empty(Path(out)) if out else None
    problems: dict[str, list[str]] = {}
    for file, report in cubismjson.check_project(root, fix=True).items():
        for problem in [report] if isinstance(report, str) else report.get("problems", []):
            problems.setdefault(problem, []).append(file)
    result = core.call("build", project=str(root), target=target, cmo3=cmo3, exportHidden=hidden)
    build = root / "build"
    note = json.loads((root / "forge.json").read_text(encoding="utf-8")) if (root / "forge.json").is_file() else {}
    built = build / f"{result['basename']}.model3.json"
    for name in note.get("extra", []):
        if (root / "cubism" / name).is_file() and not (build / name).exists():
            (build / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / "cubism" / name, build / name)
    if destination:
        shutil.copytree(build, destination, dirs_exist_ok=True)
        built = (destination / built.name).rename(destination / note.get("model3", built.name))
    puppet = rigkit.Rig(root).pj
    left_out = [] if hidden else sorted(e["id"] for e in [*puppet["parts"], *puppet["drawables"]] if e.get("isVisible") is False)
    return {"model3": str(built), "runtimeTarget": result["runtimeTarget"], "files": sum(f.is_file() for f in built.parent.rglob("*")),
            "notices": result["notices"], "jsonProblems": [{"problem": p, "files": f} for p, f in problems.items()], **({"hiddenLeftOut": left_out} if left_out else {})}


def diff(a: str, b: str) -> dict[str, Any]:
    """What differs in meaning between two models or projects."""
    def side(path: str) -> str:
        p = Path(path).expanduser().resolve()
        return str(p if (p / "puppet").is_dir() or p.is_file() else resolve_model3(p))

    return core.call("diff", a=side(a), b=side(b))


# ---------------------------------------------------------------- reading the rig


def _box(points: np.ndarray) -> list[float]:
    low, high = points.min(0), points.max(0)
    return [round(float(v), 1) for v in (*low, *(high - low))]


def describe(project: str, names: list[str]) -> dict[str, Any]:
    """Without names: the whole rig in numbers. With names: those parameters, drawables, deformers or parts in detail."""
    root = project_dir(project)
    rig = rigkit.Rig(root)
    entities = {**rig.deformers, **rig.drawables}
    axes = lambda e: {a["parameter"]: a["keys"] for a in (e.get("geometry") or {}).get("axes", [])}
    parent = lambda e: e.get("parentDeformer") or e.get("parent")
    if not names:
        bound = Counter(p for e in entities.values() for p in axes(e))
        return {"stats": rigcheck.stats(root), "structure": rigcheck.structure(root),
                "parameters": [{**{k: p.get(k) for k in ("id", "name", "min", "max", "default")}, "moves": bound[p["id"]]} for p in rig.pj["parameters"]],
                "parts": [{"id": p["id"], "name": p.get("name"), "drawables": [c["drawable"] for c in p.get("children", []) if "drawable" in c]} for p in rig.pj["parts"]]}
    out: dict[str, Any] = {}
    for name in names:
        if parameter := next((p for p in rig.pj["parameters"] if p["id"] == name), None):
            out[name] = {"kind": "parameter", **parameter, "moves": [{"id": i, "name": e.get("name"), "axes": axes(e)} for i, e in entities.items() if name in axes(e)]}
            continue
        if part := next((p for p in rig.pj["parts"] if name in (p["id"], p.get("name"))), None):
            out[name] = {"kind": "part", **part}
            continue
        found = rig.find(name)
        entity, chain = entities[found], []
        above = parent(entity)
        while above:
            chain.append(above)
            above = parent(rig.deformers[above])
        item = {"id": found, "kind": entity.get("kind", "drawable"), "name": entity.get("name"), "axes": axes(entity), "cells": len((entity.get("geometry") or {}).get("cells", [])),
                "parents": chain, "children": [i for i, e in entities.items() if parent(e) == found]}
        if found in rig.drawables:
            item |= {"box": _box(rig.drawable_canvas(found)), "vertices": len(rig.drawable_canvas(found)), "maskedBy": entity.get("maskedBy", []), "texturePage": entity.get("texturePage"),
                     "masks": [i for i, e in rig.drawables.items() if found in e.get("maskedBy", [])],
                     "glued": [g["meshB"] if g["meshA"] == found else g["meshA"] for g in rig.pj.get("glues", []) if found in (g["meshA"], g["meshB"])]}
        elif entity["kind"] == "warp":
            item |= {"box": _box(rig.lattice_canvas(found).reshape(-1, 2)), "rows": entity["rows"], "columns": entity["columns"]}
        else:
            item |= {"pivot": [round(float(v), 1) for v in rig.rotation_world(found)[0]], "geometry": entity["geometry"]}
        out[name] = item
    return out
