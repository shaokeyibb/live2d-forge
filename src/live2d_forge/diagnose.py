"""Finds defects in any model3.json, imported or your own, without changing it.

`check` returns findings: {severity, code, message, where...}. "error" means a runtime fails, or something never works or shows wrong;
"warning" means look at it: working models have them too.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import cubismjson
from .errors import ForgeError
from .model import catalogue, physics_outputs, read_json, references, resolve_model3
from .viewer import Viewer

SWAY = {"ParamAngleX": {"amplitude": 30, "period": 1.6}, "ParamAngleZ": {"amplitude": 20, "period": 2.1}, "ParamBodyAngleX": {"amplitude": 10, "period": 2.5}}


async def inspect(viewer: Viewer, model: str) -> dict[str, Any]:
    """What the model contains: the files it names and what the official runtime loads."""
    model3 = resolve_model3(model)
    info = await viewer.info(str(model3))
    info.pop("textures", None)
    for parameter in info["parameters"]:
        parameter.pop("value", None)
    outputs, files = set(physics_outputs(model3)), catalogue(model3)
    # Files the manifest does not name still work by name in every command.
    unlisted = {kind: [item["name"] for item in files[kind] if not item["listed"]] for kind in ("expressions", "motions")}
    return {**info, "model3": str(model3), "files": references(model3), "unlisted": unlisted, "physicsOutputs": [p["id"] for p in info["parameters"] if p["id"] in outputs]}


def check_files(model3: Path) -> list[dict]:
    """Files the manifest names that are not on disk (exact spelling: other systems are case-sensitive)."""
    refs = references(model3)
    named = [("error", refs["moc"]), *(("error", t) for t in refs["textures"]), *(("error", refs[k]) for k in ("physics", "pose", "displayInfo", "userData")),
             *(("error", f) for f in refs["expressions"].values()), *(("error", f) for group in refs["motions"].values() for f in group)]
    findings = [] if refs["moc"] else [{"severity": "error", "code": "no-moc", "message": "the manifest names no moc3 file", "file": model3.name}]
    for severity, name in named:
        if not name:
            continue
        path = model3.parent / name
        if not path.is_file():
            findings.append({"severity": severity, "code": "file-missing", "message": f"{name} is referenced but missing", "file": name})
        elif path.name not in {p.name for p in path.parent.iterdir()}:
            findings.append({"severity": "warning", "code": "file-case", "message": f"{name} is spelled with different upper/lower case on disk", "file": name})
    return findings


def check_json(model3: Path, parameters: set[str], parts: set[str]) -> list[dict]:
    """Bookkeeping and ids in motion3, physics3, exp3 and the manifest's groups."""
    findings = []
    for file, report in cubismjson.check_manifest(model3, parameters, parts).items():
        if report.get("missing"):
            continue  # check_files reports it
        # Editors leave curves for removed parameters behind; runtimes skip them.
        findings += [{"severity": "warning" if "unknown" in p else "error", "code": "unknown-id" if "unknown" in p else "invalid-json", "message": p, "file": file}
                     for p in dict.fromkeys(report["problems"])]
        if report.get("wrongCounts"):
            findings.append({"severity": "error", "code": "wrong-meta-count", "file": file, "expected": report["wrongCounts"],
                             "message": "Meta counts do not match the content; runtimes size buffers from them"})
    return findings


async def geometry(viewer: Viewer, model: str, parameters: list[str] | None = None, samples: int = 2) -> dict[str, Any]:
    """Every drawable at each parameter's minimum and maximum (`samples` > 2 adds the middle), against the rest pose."""
    ranges = {p["id"]: p for p in (await viewer.info(model))["parameters"]}
    targets = parameters or list(ranges)
    blocking: list[dict] = [{"parameter": p, "problem": "unknown parameter"} for p in targets if p not in ranges]
    warnings: list[dict] = []
    poses = []
    for parameter in targets:
        if spec := ranges.get(parameter):
            poses += [(parameter, v) for v in sorted({spec["min"], spec["max"]} | ({(spec["min"] + spec["max"]) / 2} if samples > 2 else set()))]
    for (parameter, value), found in zip(poses, await viewer.on_model(model, "geometry", [{p: v} for p, v in poses])):
        for item in found:
            where = {"parameter": parameter, "value": value, "drawable": item["drawable"]}
            if item["nonFinite"]:
                blocking.append({**where, "problem": "non-finite vertex"})
                continue
            if item["zero"]:
                blocking.append({**where, "problem": f"{item['zero']} zero-area triangles"})
            if item["flipped"] or item["collapsed"]:
                warnings.append({**where, "flipped": item["flipped"], "collapsed": item["collapsed"], "triangles": item["triangles"]})
    return {"parametersChecked": targets, "blocking": blocking, "warnings": warnings[:200], "warningCount": len(warnings), "ok": not blocking}


async def physics(viewer: Viewer, model: str, drive: dict[str, dict] | None = None, drive_seconds: float = 4, settle_seconds: float = 4) -> dict[str, Any]:
    """Sways the inputs, then holds still: ranges, residual motion, non-finite or out-of-range samples, and parameters
    that something else drives although physics overwrites them."""
    model3 = resolve_model3(model)
    known = {p["id"]: p for p in (await viewer.info(model))["parameters"]}
    if drive is None:
        drive = {k: v for k, v in SWAY.items() if k in known}
    elif unknown := sorted(set(drive) - set(known)):
        raise ForgeError(f"unknown parameters: {', '.join(unknown)}", "unknown-parameter", "forge inspect MODEL lists the parameters")
    report = await viewer.on_model(model, "physicsRun", drive, drive_seconds, settle_seconds)
    return {
        "driven": drive,
        "outputs": report,
        "problems": [k for k, v in report.items() if v["nonFinite"] or v["outOfRange"]],
        "notSettling": [k for k, v in report.items() if v["endRange"] > 0.05 * (v["range"][1] - v["range"][0])],
        "outputsAlsoDriven": physics_conflicts(model3),
    }


def physics_conflicts(model3: Path) -> dict[str, list[str]]:
    """Physics outputs that motions, expressions or vtube.json also drive. Physics runs after them and an
    output at weight 100 replaces their value: those curves, expressions and tracking mappings do nothing."""
    refs, base = references(model3), model3.parent
    if not refs["physics"] or not (base / refs["physics"]).is_file():
        return {}
    # A setting that reads and writes the same parameter is a filter on it (a head-lag pattern): what drives it is
    # read first, so that is not a conflict.
    outputs = {o["Destination"]["Id"] for s in read_json(base / refs["physics"])["PhysicsSettings"] for o in s["Output"]
               if o.get("Weight", 100) >= 100 and o["Destination"]["Id"] not in {i["Source"]["Id"] for i in s["Input"]}}
    driven: dict[str, list[str]] = {}

    def note(identifier: str | None, source: str) -> None:
        if identifier in outputs and source not in driven.setdefault(identifier, []):
            driven[identifier].append(source)

    for file in (f for group in refs["motions"].values() for f in group):
        if (base / file).is_file():
            for curve in read_json(base / file).get("Curves", []):
                note(curve["Id"] if curve.get("Target") == "Parameter" else None, file)
    for file in refs["expressions"].values():
        if (base / file).is_file():
            for item in read_json(base / file).get("Parameters", []):
                note(item["Id"], file)
    for tracking in base.glob("*.vtube.json"):
        for item in read_json(tracking).get("ParameterSettings", []):
            note(item.get("OutputLive2D"), f"{tracking.name}:{item.get('Input')}")
    return driven


async def check(viewer: Viewer, model: str) -> dict[str, Any]:
    """All checks as one list of findings."""
    model3 = resolve_model3(model)
    ref = str(model3)
    findings = check_files(model3)
    if any(f["code"] in ("file-missing", "no-moc") and (f.get("file") == references(model3)["moc"] or f["code"] == "no-moc" or f["file"] in references(model3)["textures"]) for f in findings):
        return _summary(model3, findings, ["files"])  # the runtime cannot load it
    info = await viewer.info(ref)
    if not info["mocConsistent"]:
        findings.append({"severity": "error", "code": "moc-inconsistent", "message": "the Core's consistency check rejects the moc3 file", "file": references(model3)["moc"]})
    findings += check_json(model3, {p["id"] for p in info["parameters"]}, {p["id"] for p in info["parts"]})
    shape = await geometry(viewer, ref)
    for item in shape["blocking"]:
        # Effects scaled away to nothing have zero-area triangles; Live2D's own samples do. NaN never draws.
        broken = "non-finite" in item["problem"]
        findings.append({"severity": "error" if broken else "warning", "code": "non-finite-vertices" if broken else "zero-area-triangles", "message": item["problem"], **{k: item[k] for k in ("parameter", "value", "drawable") if k in item}})
    for item in shape["warnings"]:
        parts = [f"{item[k]} {k}" for k in ("flipped", "collapsed") if item[k]]
        findings.append({"severity": "warning", "code": "folded-triangles", "message": f"{' and '.join(parts)} of {item['triangles']} triangles", **{k: item[k] for k in ("parameter", "value", "drawable")}})
    if info["hasPhysics"]:
        sway = await physics(viewer, ref)
        for name in sway["problems"]:
            findings.append({"severity": "error", "code": "physics-invalid", "message": "physics produces non-finite or out-of-range values", "parameter": name})
        for name in sway["notSettling"]:
            findings.append({"severity": "warning", "code": "physics-restless", "message": "still swinging 3.5 s after the head stops", "parameter": name})
        for name, sources in sway["outputsAlsoDriven"].items():
            findings.append({"severity": "warning", "code": "physics-overrides", "message": "physics overwrites this parameter, so these sources do nothing", "parameter": name, "sources": sources})
    return _summary(model3, findings, ["files", "json", "moc", "geometry", *(["physics"] if info["hasPhysics"] else [])])


def _summary(model3: Path, findings: list[dict], ran: list[str]) -> dict[str, Any]:
    findings.sort(key=lambda f: f["severity"] != "error")
    errors = sum(f["severity"] == "error" for f in findings)
    return {"model3": str(model3), "ok": errors == 0, "errors": errors, "warnings": len(findings) - errors, "checked": ran, "findings": findings}
