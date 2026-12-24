"""Read and write the bulk arrays of an unpacked UMA puppet.

Bulk arrays live in little-endian buffer entries and are named from the JSON by accessors:
objects holding exactly `buffer`, `byteOffset`, `byteLength`, `count` and `componentType`
(UMA §4.9).  Everything else in the puppet is plain JSON the host model edits directly.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .errors import ForgeError

ACCESSOR_KEYS = {"buffer", "byteOffset", "byteLength", "count", "componentType"}
DTYPES = {"float32": np.dtype("<f4"), "int32": np.dtype("<i4")}
# Fields whose arrays are interleaved (x, y) pairs.
PAIR_FIELDS = {"canvasPositions", "localPositions", "uvs", "controlPoints", "positionDeltas"}


def is_accessor(value: Any) -> bool:
    return isinstance(value, dict) and set(value) == ACCESSOR_KEYS


def _resolve(root: Any, path: str) -> tuple[Any, str | int, Any]:
    """Walks a slash path; list elements match their `id` (or `parameter`) field or a numeric index.

    Returns (container, key, value) for the last segment.
    """
    segments = [segment for segment in path.strip("/").split("/") if segment]
    if not segments:
        raise ForgeError("empty path", "bad-path")
    container: Any = None
    key: str | int = ""
    node = root
    walked: list[str] = []
    for segment in segments:
        container = node
        if isinstance(node, dict):
            if segment not in node:
                raise ForgeError(f"'{segment}' not found under /{'/'.join(walked)}; keys: {sorted(node)}", "bad-path")
            key = segment
            node = node[segment]
        elif isinstance(node, list):
            index = next(
                (i for i, item in enumerate(node) if isinstance(item, dict) and segment in (item.get("id"), item.get("parameter"))),
                None,
            )
            if index is None and segment.lstrip("-").isdigit():
                index = int(segment)
            if index is None or not -len(node) <= index < len(node):
                raise ForgeError(f"no element '{segment}' in list at /{'/'.join(walked)} ({len(node)} items)", "bad-path")
            key = index
            node = node[index]
        else:
            raise ForgeError(f"cannot descend into a scalar at /{'/'.join(walked)}", "bad-path")
        walked.append(segment)
    return container, key, node


class Puppet:
    """A project's puppet in memory: `pj` is puppet.json, arrays are read and written by slash path. Nothing reaches
    the disk before save()."""

    def __init__(self, project: str | Path):
        self.project = Path(project)
        self.path = self.project / "puppet" / "model" / "puppet.json"
        if not self.path.is_file():
            raise ForgeError(f"{self.project} is not a Forge project with a puppet", "not-a-project", "forge unpack MODEL -o PROJECT makes one")
        self.pj = json.loads(self.path.read_text(encoding="utf-8"))
        for key in ("parameters", "parts", "deformers", "drawables", "glues"):
            self.pj.setdefault(key, [])  # left out of the file when empty
        self._buffers: dict[str, bytearray] = {}

    def buffer(self, name: str) -> bytearray:
        if name not in self._buffers:
            file = self.project / "puppet" / name
            self._buffers[name] = bytearray(file.read_bytes()) if file.exists() else bytearray()
        return self._buffers[name]

    def at(self, path: str) -> Any:
        return _resolve(self.pj, path)[2]

    def _accessor(self, path: str) -> dict:
        node = self.at(path)
        if not is_accessor(node):
            raise ForgeError(f"/{path} is not a bulk array; it is plain JSON in puppet.json", "bad-path")
        return node

    def read(self, path: str) -> np.ndarray:
        """The array at `path`; (n, 2) for fields that hold points."""
        node = self._accessor(path)
        raw = bytes(self.buffer(node["buffer"])[node["byteOffset"]:node["byteOffset"] + node["byteLength"]])
        values = np.frombuffer(raw, dtype=DTYPES[node["componentType"]], count=node["count"])
        return (values.reshape(-1, 2) if path.rsplit("/", 1)[-1] in PAIR_FIELDS else values).astype(np.float64)

    def write(self, path: str, values: Any) -> None:
        node = self._accessor(path)
        node.update(self.append(values, node["componentType"], node["buffer"]))

    def append(self, values: Any, component: str = "float32", buffer: str = "model/buffers.bin") -> dict:
        """Adds an array to the buffer and returns its accessor. The next build lays the buffer out afresh."""
        array = np.asarray(values, dtype=np.float64).reshape(-1)
        if not np.all(np.isfinite(array)):
            raise ForgeError("array values must be finite", "bad-value")
        if component == "int32" and not np.all(array == np.round(array)):
            raise ForgeError("this array takes whole numbers", "bad-value")
        data, target = array.astype(DTYPES[component]).tobytes(), self.buffer(buffer)
        target.extend(b"\0" * (-len(target) % 8))
        accessor = {"buffer": buffer, "byteOffset": len(target), "byteLength": len(data), "count": int(array.size), "componentType": component}
        target.extend(data)
        return accessor

    def save(self) -> None:
        for name, data in self._buffers.items():
            (self.project / "puppet" / name).write_bytes(data)
        self.path.write_text(json.dumps(self.pj, indent="\t", ensure_ascii=False), encoding="utf-8")
