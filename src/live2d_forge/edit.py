"""`forge edit`: a list of operations on a project's puppet. All of them happen, or none."""

from __future__ import annotations

import inspect
import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable

from . import core, rigkit, texture
from .errors import ForgeError
from .project import project_dir
from .rigkit import Rig

# Done by forge-core on its own copy of the puppet, so consecutive ones go there together.
CORE = {"create_warp", "create_rotation", "reparent", "bind", "add_key", "remove_key", "mirror_keyforms", "glue", "unglue", "skin", "face_xy", "rename"}
OPERATIONS: dict[str, Callable] = {}


def operation(function: Callable) -> Callable:
    OPERATIONS[function.__name__.rstrip("_")] = function
    return function


@operation
def shape(rig: Rig, targets: list[str], ops: list[dict]) -> None:
    rigkit.reshape(rig, targets, ops)


@operation
def keyforms(rig: Rig, targets: list[str], keyforms: list[dict], add: bool = False) -> None:
    rigkit.keyforms(rig, targets, keyforms, add)


@operation
def amplify(rig: Rig, parameter: str, factor: float, targets: list[str] | None = None) -> Any:
    return rigkit.amplify(rig, parameter, factor, targets)


@operation
def head_turn(rig: Rig, regions: list[dict], center: list[float], radius: list[float], angle_x: float = 15, angle_y: float = 4) -> Any:
    return rigkit.head_turn(rig, regions, center, radius, angle_x, angle_y)["turned"]


@operation
def mask(rig: Rig, targets: list[str], by: list[str]) -> None:
    for did in map(rig.drawable_id, targets):
        rig.drawables[did]["maskedBy"] = [rig.drawable_id(b) for b in by]
        if not by:
            del rig.drawables[did]["maskedBy"]


@operation
def opacity(rig: Rig, targets: list[str], parameter: str, keys: list[list[float]]) -> None:
    if parameter not in rig.defaults:
        raise ForgeError(f"no parameter {parameter!r}", "unknown-parameter", "create it first with the operation 'parameter'")
    if len(keys) < 2 or [k for k, _ in keys] != sorted({k for k, _ in keys}) or not all(0 <= v <= 1 for _, v in keys):
        raise ForgeError("keys must be two or more [parameter value, opacity 0..1] with rising values", "bad-operation")
    for did in map(rig.find, targets):
        item = rig.drawables.get(did) or rig.deformers[did]
        item.setdefault("channels", {})["opacity"] = {"axes": [{"parameter": parameter, "keys": [float(k) for k, _ in keys]}],
                                                      "cells": [{"coordinate": [i], "value": float(v)} for i, (_, v) in enumerate(keys)]}


@operation
def parameter(rig: Rig, id: str, name: str | None = None, min: float | None = None, max: float | None = None, default: float | None = None) -> None:
    """Creates a parameter or changes one."""
    given = {k: v for k, v in {"name": name, "min": min, "max": max, "default": default}.items() if v is not None}
    found = next((p for p in rig.pj["parameters"] if p["id"] == id), None)
    if found is None:
        found = {"id": id, "name": id, "min": 0.0, "max": 1.0, "default": 0.0}
        rig.pj["parameters"].append(found)
        if isinstance(rig.pj.get("parameterTree"), list):
            rig.pj["parameterTree"].append({"parameter": id})
    found.update(given)
    if not found["min"] <= found["default"] <= found["max"] or found["min"] == found["max"]:
        raise ForgeError(f"{id}: min <= default <= max does not hold", "bad-operation")


@operation
def texture_(rig: Rig, target: str, png: str) -> Any:
    return texture.put(rig, target, png)


@operation
def add_layers(rig: Rig, layers: list[dict]) -> Any:
    parts = {p["id"] for p in rig.pj["parts"]}
    for layer in layers:
        if layer.get("part") not in parts:
            raise ForgeError(f"no part {layer.get('part')!r}", "unknown-object", "forge rig PROJECT lists the parts")
        layer["parent"] = rig.find(layer["parent"]) if layer.get("parent") else None
    return rigkit.add_layers(rig, layers)["added"]


@operation
def array(rig: Rig, path: str, values: list) -> None:
    if len(rig.read(path)) != len(values) and "indices" not in path:
        raise ForgeError(f"/{path} holds {len(rig.read(path))} entries, got {len(values)}", "bad-value", "keep the count: other arrays of the object depend on it")
    rig.write(path, values)


@operation
def set_(rig: Rig, path: str, value: Any) -> None:
    """One plain value of puppet.json; the last key may be new."""
    head, _, last = path.strip("/").rpartition("/")
    holder = rig.at(head) if head else rig.pj
    if isinstance(holder, list) or isinstance(holder.get(last), (dict, list)):
        raise ForgeError(f"/{path} is not a plain value", "bad-path")
    holder[last] = value


def _call(function: Callable, rig: Rig, arguments: dict) -> Any:
    try:
        inspect.signature(function).bind(rig, **arguments)
    except TypeError as error:
        raise ForgeError(str(error), "bad-operation", f"arguments: {', '.join(list(inspect.signature(function).parameters)[1:])}") from None
    return function(rig, **arguments)


def apply(project: str, operations: list[dict]) -> dict[str, Any]:
    root = project_dir(project)
    if not isinstance(operations, list) or not all(isinstance(o, dict) for o in operations):
        raise ForgeError("the operations are not a JSON list of objects", "bad-operation")
    known = CORE | set(OPERATIONS)
    for number, item in enumerate(operations):
        if item.get("op") not in known:
            raise ForgeError(f"operation {number}: unknown op {item.get('op')!r}", "bad-operation", f"use one of: {', '.join(sorted(known))}")
    results: list[Any] = []
    with tempfile.TemporaryDirectory(dir=root, prefix=".edit-") as folder:
        copy = Path(folder)  # a project of its own, swapped in at the end
        shutil.copytree(root / "puppet", copy / "puppet")
        number = 0
        try:
            while number < len(operations):
                first = number
                if operations[number]["op"] in CORE:
                    while number < len(operations) and operations[number]["op"] in CORE:
                        number += 1
                    batch, number = operations[first:number], first
                    results += core.call("rig", project=str(copy), operations=batch)["results"]
                    number = first + len(batch)
                    continue
                rig = Rig(copy)
                while number < len(operations) and operations[number]["op"] not in CORE:
                    item = dict(operations[number])
                    results.append(_call(OPERATIONS[item.pop("op")], rig, item))
                    rig.index()
                    number += 1
                rig.save()
        except (ForgeError, KeyError, ValueError, TypeError, IndexError, OSError) as error:
            message = f"missing {error}" if isinstance(error, KeyError) else str(error)
            if inner := re.match(r"operation (\d+)(?: \(\w+\))?:? ", message):  # forge-core counts within its batch
                message, number = message[inner.end():], number + int(inner[1])
            known_error = isinstance(error, ForgeError)
            raise ForgeError(f"operation {number} ({operations[number]['op']}): {message}; nothing was changed",
                             error.code if known_error and error.code != "core-refused" else "bad-operation", error.fix if known_error else None) from error
        (root / "puppet").rename(copy / "before")
        (copy / "puppet").rename(root / "puppet")
    return {"applied": len(operations), "results": results}


def load(source: str) -> Any:
    """JSON given inline, as a file, or on stdin (-)."""
    import sys

    try:
        text = sys.stdin.read() if source == "-" else source if source.lstrip()[:1] in "[{" else Path(source).expanduser().read_text(encoding="utf-8")
        return json.loads(text)
    except (OSError, ValueError) as error:
        raise ForgeError(f"cannot read JSON from {source[:80]}: {error}", "invalid-json") from None
