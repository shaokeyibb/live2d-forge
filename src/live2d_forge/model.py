"""Model files on disk: finding a model3.json and reading what it references. No runtime involved."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import ForgeError


def resolve_model3(model: str | Path) -> Path:
    """A model3.json path, a moc3 next to one, a folder holding exactly one, or a Forge project (its build)."""
    path = Path(model).expanduser().resolve()
    if path.is_dir():
        manifests = sorted((path / "cubism").glob("*.model3.json"))
        if manifests or (path / "puppet").is_dir():
            basename = manifests[0].name[: -len(".model3.json")] if manifests else path.name
            built = path / "build" / f"{basename}.model3.json"
            if not built.is_file():
                raise ForgeError(f"the project {path} has no build yet", "not-built", "forge pack PROJECT")
            return built
        found = sorted(path.glob("*.model3.json"))
        if len(found) == 1:
            return found[0]
        if found:
            raise ForgeError(f"{path} holds {len(found)} models: {', '.join(f.name for f in found)}", "ambiguous-model", "pass one of the model3.json files")
    elif path.is_file():
        if path.name.lower().endswith(".model3.json"):
            return path
        if path.suffix.lower() == ".moc3":
            sibling = path.with_name(path.name[: -len(".moc3")] + ".model3.json")
            if sibling.is_file():
                return sibling
    raise ForgeError(f"no Live2D model at {path}", "model-not-found", "pass a .model3.json file, or a folder that holds one")


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ForgeError(f"no such file: {path}", "file-not-found") from None
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ForgeError(f"{path} is not valid JSON: {error}", "invalid-json") from None


def references(model3: Path) -> dict[str, Any]:
    """The manifest's file references as {textures, physics, pose, displayInfo, expressions, motions}, relative paths."""
    refs = read_json(model3).get("FileReferences", {})
    return {
        "moc": refs.get("Moc"),
        "textures": refs.get("Textures", []),
        "physics": refs.get("Physics"),
        "pose": refs.get("Pose"),
        "displayInfo": refs.get("DisplayInfo"),
        "userData": refs.get("UserData"),
        "expressions": {e.get("Name") or e["File"]: e["File"] for e in refs.get("Expressions", [])},
        "motions": {name: [m["File"] for m in group] for name, group in refs.get("Motions", {}).items()},
    }


def catalogue(model3: Path) -> dict[str, Any]:
    """Every expression and motion of the model: those the manifest names, then other files in its folder (models made
    for VTube Studio often name none), with the names people gave the parameters."""
    base, refs = model3.parent, references(model3)

    def collect(suffix: str, named: list[tuple[str, str]]) -> list[dict]:
        found, seen = [], set()
        others = sorted([*base.glob(f"*{suffix}"), *base.glob(f"*/*{suffix}")])
        for name, path, listed in [*((n, base / f, True) for n, f in named), *((p.name[: -len(suffix)], p, False) for p in others)]:
            if path.is_file() and path.resolve() not in seen:
                seen.add(path.resolve())
                found.append({"name": name, "path": str(path), "listed": listed})
        return found

    stem = lambda f, suffix: Path(f).name.removesuffix(suffix)
    display = base / refs["displayInfo"] if refs["displayInfo"] else None
    names = {p["Id"]: p.get("Name", "") for p in read_json(display).get("Parameters", [])} if display and display.is_file() else {}
    return {
        "name": stem(model3, ".model3.json"),
        "expressions": collect(".exp3.json", [(stem(n, ".exp3.json"), f) for n, f in refs["expressions"].items()]),
        "motions": collect(".motion3.json", [(stem(f, ".motion3.json"), f) for group in refs["motions"].values() for f in group]),
        "parameterNames": names,
    }


def sidecar(model3: Path, name: str, suffix: str) -> Path:
    """An expression or motion by path (absolute, or relative to the model) or by name."""
    for candidate in (Path(name).expanduser(), model3.parent / name):
        if candidate.is_file():
            return candidate.resolve()
    kind = "expression" if suffix == ".exp3.json" else "motion"
    known = {stem: item["path"] for item in reversed(catalogue(model3)[f"{kind}s"]) for stem in (Path(item["path"]).name.removesuffix(suffix), item["name"])}
    if name.removesuffix(suffix) in known:
        return Path(known[name.removesuffix(suffix)])
    raise ForgeError(f"{model3.name} has no {kind} {name!r}", f"unknown-{kind}", f"use one of: {', '.join(sorted(known))}" if known else f"the model has no {kind}s")


def physics_outputs(model3: Path) -> list[str]:
    """Ids of the parameters the physics writes."""
    physics = references(model3)["physics"]
    if not physics or not (model3.parent / physics).is_file():
        return []
    return sorted({o["Destination"]["Id"] for s in read_json(model3.parent / physics).get("PhysicsSettings", []) for o in s.get("Output", [])})
