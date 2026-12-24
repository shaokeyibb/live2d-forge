"""The forge command. One JSON object on stdout, progress on stderr.

Exit status: 0 done, 1 failed (stdout holds {"error": {code, message, fix}}), 2 wrong usage, 3 `check` found errors, or `compare` or `diff` found a difference.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .errors import ForgeError

EPILOG = """MODEL is a .model3.json, a folder that holds one, or a Forge project. Only edit and pack write, and only in a Forge project.
Regions are x,y,width,height in canvas pixels; write --region=-10,0,... when the first number is negative."""


# ---------------------------------------------------------------- argument types


def _setting(text: str) -> tuple[str, float]:
    name, sep, value = text.partition("=")
    try:
        return (name, float(value)) if sep and name else _bad(f"{text!r} is not PARAMETER=VALUE")
    except ValueError:
        return _bad(f"{value!r} is not a number")


def _bad(message: str) -> Any:
    raise argparse.ArgumentTypeError(message)


def _numbers(count: int | None = None):
    def parse(text: str) -> list[float]:
        try:
            values = [float(v) for v in text.split(",")]
        except ValueError:
            _bad(f"{text!r} is not a list of numbers separated by commas")
        return values if count in (None, len(values)) else _bad(f"expected {count} numbers, got {len(values)}")

    return parse


def _size(text: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)(?:x(\d+))?", text)
    if not match or not all(0 < int(n) <= 8192 for n in match.groups() if n):
        _bad(f"{text!r} is not a size such as 768 or 1920x1080")
    return int(match[1]), int(match[2] or match[1])


def _color(text: str) -> list[float]:
    if text == "transparent":
        return [0, 0, 0, 0]
    match = re.fullmatch(r"#?([0-9a-fA-F]{6})", text) or _bad(f"{text!r} is not a colour such as #d9d9d9, or 'transparent'")
    return [int(match[1][i:i + 2], 16) / 255 for i in (0, 2, 4)] + [1]


def _local(path: str) -> str:
    """Windows paths work from WSL2 too, since that is where recordings are."""
    from .doctor import is_wsl

    if re.match(r"[A-Za-z]:[\\/]", path) and is_wsl():
        return subprocess.run(["wslpath", "-u", path], capture_output=True, text=True, check=True).stdout.strip()
    return path


# ---------------------------------------------------------------- commands: (viewer, arguments) -> (result, exit status)


async def _inspect(viewer, a):
    from .diagnose import inspect

    return await inspect(viewer, a.model), 0


async def _check(viewer, a):
    from .diagnose import check

    result = await check(viewer, a.model)
    return result, 0 if result["ok"] else 3


async def _render(viewer, a):
    from . import render

    png = await render.render(viewer, a.model, dict(a.set), expression=a.expression, motion=a.motion, motion_time=a.time, simulate=a.settle,
                              region=a.region, width=a.size[0], height=a.size[1], background=a.background)
    return {"file": render.write(a.out, png), "size": list(a.size)}, 0


async def _sweep(viewer, a):
    from . import render

    png = await render.sweep(viewer, a.model, a.parameter, a.values, fixed=dict(a.set), region=a.region, cell=a.cell, simulate=a.settle, reference=a.reference)
    return {"file": render.write(a.out, png)}, 0


async def _drawables(viewer, a):
    result = await viewer.drawables(a.model, dict(a.set), a.settle, False)
    if a.at:
        x, y = a.at
        inside = lambda d: d["bbox"] and d["visible"] and d["opacity"] > 0.01 and d["bbox"][0] <= x <= d["bbox"][2] and d["bbox"][1] <= y <= d["bbox"][3]
        result = sorted(filter(inside, result), key=lambda d: (d["bbox"][2] - d["bbox"][0]) * (d["bbox"][3] - d["bbox"][1]))
    if a.id:
        if unknown := sorted(set(a.id) - {d["id"] for d in result}):
            raise ForgeError(f"unknown drawables: {', '.join(unknown)}", "unknown-drawable", "forge drawables MODEL lists them")
        result = [d for d in result if d["id"] in a.id]
    return {"drawables": result}, 0


async def _compare(viewer, a):
    from . import render

    [(report, heatmap)] = await render.compare(viewer, a.a, a.b, [dict(a.set)], a.size[0], region=a.region, expression=a.expression)
    if a.out:
        report["heatmap"] = render.write(a.out, heatmap)
    return report, 0 if report["pixelsOverThreshold"] == 0 else 3


async def _play(viewer, a):
    from . import motion

    return await motion.record(viewer, a.model, a.out, a.trace, a.fps, a.region, a.size[0], not a.no_physics, a.reference), 0


async def _unpack(viewer, a):
    from .project import unpack

    return unpack(a.source, a.out), 0


async def _rig(viewer, a):
    from . import project, rigkit

    if a.edge:
        points = rigkit.mesh_edge(rigkit.Rig(project.project_dir(a.project)), a.name[0] if a.name else "", a.edge)
        return {"points": rigkit.fit_curve(points, a.fit) if a.fit else points}, 0
    if a.array:
        return {"values": rigkit.Rig(project.project_dir(a.project)).read(a.array).tolist()}, 0
    return project.describe(a.project, a.name), 0


async def _edit(viewer, a):
    from .edit import apply, load

    return apply(a.project, load(a.operations)), 0


async def _texture(viewer, a):
    from .project import project_dir
    from .rigkit import Rig
    from .texture import cut

    return cut(Rig(project_dir(a.project)), a.drawable, a.out), 0


async def _pack(viewer, a):
    from .project import pack

    return pack(a.project, a.out, a.target, a.cmo3, a.keep_hidden), 0


async def _diff(viewer, a):
    from .project import diff

    result = diff(a.a, a.b)
    return result, 0 if result["identical"] else 3


async def _qa(viewer, a):
    from .qa import run

    return await run(viewer, a.project, master_path=a.master, reference_model=a.reference, out_dir=a.out), 0


async def _art(viewer, a):
    from .art import run
    from .edit import load

    return await asyncio.to_thread(run, a.operation, load(a.arguments)), 0


async def _take(viewer, a):
    from .model import physics_outputs, resolve_model3
    from .perform.take import convert

    return convert(_local(a.session), skip=set(physics_outputs(resolve_model3(a.without_physics))) if a.without_physics else set()), 0


async def _perform(viewer, a):
    from .perform.compose import compose

    def progress(done: int, total: int) -> None:
        if sys.stderr.isatty() or done * 10 // total != max(0, done - 12) * 10 // total:
            print(f"{done}/{total} frames", file=sys.stderr, flush=True)

    return await compose(viewer, _local(a.session), a.model, _local(a.out), raw=a.raw, at=a.at, fps=a.fps, size=a.size, region=a.region,
                         workers=a.workers, video=_local(a.video) if a.video else None, progress=progress), 0


async def _doctor(viewer, a):
    from .doctor import run

    result = await run()
    return result, 0 if result["ok"] else 1


async def _view(viewer, a):
    from .model import resolve_model3
    from .viewer import start_server

    model3 = str(resolve_model3(a.model))
    server = await asyncio.to_thread(start_server, a.port)
    _emit({"url": server.page_url(model=model3)})
    print("serving until Ctrl+C", file=sys.stderr)
    try:
        await asyncio.Event().wait()
    finally:
        server.close()


def _record(arguments: list[str]) -> int:
    """Runs the recorder script where VTube Studio is: under Windows Python when this is WSL2."""
    from .doctor import is_wsl

    script = Path(__file__).with_name("perform") / "record.py"
    if is_wsl():
        if not shutil.which("uv.exe"):
            raise ForgeError("recording from WSL2 needs uv on Windows", "windows-uv-missing", "in PowerShell: winget install astral-sh.uv")
        windows = subprocess.run(["wslpath", "-w", str(script)], capture_output=True, text=True, check=True).stdout.strip()
        command = ["uv.exe", "run", "--quiet", "--script", windows]
        arguments = [subprocess.run(["wslpath", "-w", a], capture_output=True, text=True).stdout.strip() or a if a.startswith("/") else a for a in arguments]
    elif importlib.util.find_spec("websockets") and importlib.util.find_spec("sounddevice"):
        command = [sys.executable, str(script)]
    elif uv := shutil.which("uv"):
        command = [uv, "run", "--quiet", "--script", str(script)]
    else:
        raise ForgeError("recording needs websockets and sounddevice", "record-missing", "pip install 'live2d-forge[record]'")
    process = subprocess.Popen(command + arguments, stdout=subprocess.PIPE)
    while True:
        try:
            output = process.communicate()[0].decode("utf-8", "replace")
            break
        except KeyboardInterrupt:  # the recorder got it too and is saving
            continue
    try:
        result = json.loads(output)
    except ValueError:  # --help, or a crash that has already printed its traceback
        sys.stdout.write(output)
        return process.returncode
    if "session" in result:
        result["session"] = _local(result["session"])
    _emit(result)
    return process.returncode


# ---------------------------------------------------------------- parser


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="forge", description="Diagnose, render, edit, build and perform Live2D models.",
                                  epilog=EPILOG + "\n\n" + __doc__.split("\n\n", 1)[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = top.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def command(name: str, function, help: str, model: bool = True) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help, description=help, epilog=EPILOG if model else None)
        sub.set_defaults(run=function)
        if model:
            sub.add_argument("model", metavar="MODEL", type=_local)
        return sub

    def pose(sub, settle: bool = True) -> None:
        sub.add_argument("--set", metavar="PARAMETER=VALUE", type=_setting, action="append", default=[], help="repeatable; other parameters stay at their default")
        if settle:
            sub.add_argument("--settle", metavar="SECONDS", type=float, default=0, help="run physics this long first")

    def region(sub) -> None:
        sub.add_argument("--region", metavar="X,Y,W,H", type=_numbers(4), help="close-up in canvas pixels (default: the whole canvas)")

    command("doctor", _doctor, "report what works on this machine and how to fix the rest", model=False)
    command("inspect", _inspect, "parameters, parts, canvas and files of a model")
    command("check", _check, "find defects: missing files, wrong JSON, broken or folded triangles, physics that never settles or overrides")

    sub = command("render", _render, "render one pose to a PNG")
    sub.add_argument("-o", "--out", required=True, metavar="PNG")
    pose(sub)
    sub.add_argument("--expression", metavar="NAME", help="name or .exp3.json file, fully faded in")
    sub.add_argument("--motion", metavar="NAME", help="name or .motion3.json file, sampled at --time")
    sub.add_argument("--time", type=float, default=0, metavar="SECONDS")
    region(sub)
    sub.add_argument("--size", type=_size, default=(768, 768), metavar="WxH")
    sub.add_argument("--background", type=_color, default=[0, 0, 0, 0], metavar="#RRGGBB", help="default: transparent")

    sub = command("sweep", _sweep, "render one parameter at several values side by side")
    sub.add_argument("parameter")
    sub.add_argument("-o", "--out", required=True, metavar="PNG")
    sub.add_argument("--values", type=_numbers(), metavar="A,B,...", help="default: five values across the range")
    pose(sub)
    region(sub)
    sub.add_argument("--cell", type=int, default=320, metavar="PX")
    sub.add_argument("--reference", metavar="MODEL", type=_local, help="second row: this model at the same values and body area")

    sub = command("drawables", _drawables, "measure drawables at a pose: visibility, opacity, order, bounding box")
    pose(sub)
    sub.add_argument("--id", action="append", default=[], help="repeatable; default: all")
    sub.add_argument("--at", type=_numbers(2), metavar="X,Y", help="only what lies around this canvas pixel, smallest first")

    sub = command("unpack", _unpack, "take a model apart into an editable project (moc3, model3.json, cmo3; PSD and KRA become layers)", model=False)
    sub.add_argument("source", metavar="FILE", type=_local)
    sub.add_argument("-o", "--out", required=True, metavar="PROJECT")

    sub = command("rig", _rig, "read a project's rig: everything in numbers, or parameters, drawables, deformers and parts in detail", model=False)
    sub.add_argument("project", metavar="PROJECT", type=_local)
    sub.add_argument("name", metavar="NAME", nargs="*", help="ids or names; default: an overview")
    sub.add_argument("--edge", choices=("top", "bottom"), help="the outline of the drawable NAME on that side, as canvas points")
    sub.add_argument("--fit", type=int, default=0, metavar="DEGREE", help="smooth --edge with a polynomial, usually 2")
    sub.add_argument("--array", metavar="PATH", help="a bulk array, such as deformers/ID/geometry/cells/0/controlPoints")

    sub = command("edit", _edit, "apply a JSON list of operations to a project: shapes, keyforms, deformers, parameters, masks, textures. All or none", model=False)
    sub.add_argument("project", metavar="PROJECT", type=_local)
    sub.add_argument("operations", metavar="JSON", help="the list itself, a file, or - for stdin; see references/edit.md of the Skill")

    sub = command("texture", _texture, "cut a drawable's piece out of the texture; the operation 'texture' of edit puts it back", model=False)
    sub.add_argument("project", metavar="PROJECT", type=_local)
    sub.add_argument("drawable", metavar="NAME")
    sub.add_argument("-o", "--out", required=True, metavar="PNG")

    sub = command("pack", _pack, "compile a project into a model", model=False)
    sub.add_argument("project", metavar="PROJECT", type=_local)
    sub.add_argument("-o", "--out", metavar="DIR", help="a new folder for the finished model; default: PROJECT/build")
    sub.add_argument("--target", metavar="VERSION", help="moc3 version, such as 5.0; default: the source's, or 5.0")
    sub.add_argument("--cmo3", action="store_true", help="also write a file for the Cubism Editor")
    sub.add_argument("--keep-hidden", action="store_true", help="keep hidden parts and drawables, which the Cubism Editor also leaves out")

    sub = command("diff", _diff, "what differs in meaning between two models or projects", model=False)
    sub.add_argument("a", metavar="A", type=_local)
    sub.add_argument("b", metavar="B", type=_local)

    sub = command("qa", _qa, "examine a rigged project: rest pose against the drawing, every parameter at its extremes; writes pictures", model=False)
    sub.add_argument("project", metavar="PROJECT", type=_local)
    sub.add_argument("--master", metavar="PNG", type=_local, help="the drawing it must match at rest; default: the one its layers came from")
    sub.add_argument("--reference", metavar="MODEL", type=_local, help="a good model to compare the amount of motion with")
    sub.add_argument("-o", "--out", metavar="DIR", help="default: PROJECT/qa")

    from .art import OPERATIONS, describe

    sub = command("art", _art, "make model art: generate, cut, check and place parts, then turn them into a puppet", model=False)
    sub.formatter_class, sub.epilog = argparse.RawDescriptionHelpFormatter, "Operations and their arguments:\n\n" + describe()
    sub.add_argument("operation", choices=OPERATIONS, metavar="OPERATION")
    sub.add_argument("arguments", metavar="JSON", help="an object, a file, or - for stdin")

    sub = command("compare", _compare, "pixel differences of two models at one pose", model=False)
    sub.add_argument("a", metavar="MODEL_A", type=_local)
    sub.add_argument("b", metavar="MODEL_B", type=_local)
    pose(sub, settle=False)
    sub.add_argument("--expression", metavar="NAME", help="shown by the models that have it")
    region(sub)
    sub.add_argument("-o", "--out", metavar="PNG", help="write a heatmap: differences in red on the darkened first model")
    sub.add_argument("--size", type=_size, default=(768, 768), metavar="PX")

    sub = command("play", _play, "play a motion with physics: frames, an animated WebP and contact sheets")
    sub.add_argument("-o", "--out", required=True, metavar="DIR")
    sub.add_argument("--trace", default="standard", help="'standard' (14 s of looking around, blinking, talking), a motion of the model, or a JSON list of {parameter: value} per frame")
    sub.add_argument("--fps", type=int, default=30)
    region(sub)
    sub.add_argument("--size", type=_size, default=(480, 480), metavar="PX")
    sub.add_argument("--no-physics", action="store_true")
    sub.add_argument("--reference", metavar="MODEL", type=_local, help="play it next to this model")

    sub = command("view", _view, "open a live, interactive page for a person; prints its address and serves until stopped")
    sub.add_argument("--port", type=int, default=0)

    commands.add_parser("record", help="record VTube Studio (parameters, events, microphone) without a time limit", add_help=False)

    sub = command("take", _take, "turn a recording into take.motion3.json and timeline.json", model=False)
    sub.add_argument("session")
    sub.add_argument("--without-physics", metavar="MODEL", type=_local, help="leave out what this model's physics drives, for playback elsewhere")

    sub = command("perform", _perform, "render a recording with its edit.json applied, to PNG frames with alpha")
    sub.add_argument("session", metavar="SESSION")
    sub.add_argument("-o", "--out", required=True, metavar="DIR")
    sub.add_argument("--raw", action="store_true", help="ignore edit.json")
    sub.add_argument("--at", type=_numbers(), metavar="S,S,...", help="only these seconds: check key frames first")
    sub.add_argument("--video", metavar="MOV", help="also encode ProRes 4444 with alpha and the recorded sound")
    sub.add_argument("--fps", type=float, default=30)
    sub.add_argument("--size", type=_size, metavar="WxH", help="default: the region's shape, 1080 on the long side")
    region(sub)
    sub.add_argument("--workers", type=int, default=6, help="pages rendering at once")
    return top


def _format(value: Any, indent: int = 0) -> str:
    """JSON with everything that fits on a line kept on one: an agent pays for each line it reads."""
    line = json.dumps(value, ensure_ascii=False)
    if len(line) + indent <= 160 or not isinstance(value, (dict, list)):
        return line
    pad = "\n" + " " * (indent + 1)
    items = [f"{json.dumps(str(k), ensure_ascii=False)}: {_format(v, indent + 1)}" for k, v in value.items()] if isinstance(value, dict) else [_format(v, indent + 1) for v in value]
    opening, closing = "{}" if isinstance(value, dict) else "[]"
    return f"{opening}{pad}{(',' + pad).join(items)}\n{' ' * indent}{closing}"


def _emit(result: Any) -> None:
    print(_format(result), flush=True)


async def _run(arguments: argparse.Namespace) -> int:
    from .viewer import Viewer

    async with Viewer() as viewer:
        result, status = await arguments.run(viewer, arguments)
    _emit(result)
    return status


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        if sys.argv[1:2] == ["record"]:  # its own parser, possibly in another Python
            sys.exit(_record(sys.argv[2:]))
        sys.exit(asyncio.run(_run(parser().parse_args())))
    except KeyboardInterrupt:
        sys.exit(130)
    except BaseExceptionGroup as group:  # one of several rendering pages failed
        errors = [e for e in group.exceptions if isinstance(e, ForgeError)]
        if not errors:
            raise
        _emit({"error": errors[0].as_dict()})
    except ForgeError as error:
        _emit({"error": error.as_dict()})
    sys.exit(1)


if __name__ == "__main__":
    main()
