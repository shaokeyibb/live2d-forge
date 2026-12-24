"""Applies an edit.json (mouth shapes and expressions, on the audio's timeline) to a recorded take."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..errors import ForgeError
from ..model import read_json, sidecar

FPS = 60
VOWELS = "AIUEO"
OPEN = "ParamMouthOpenY"
FORM = {"A": (1, 0), "I": (0.3, 1), "U": (0.35, -1), "E": (0.5, 0.6), "O": (0.75, -0.6)}  # opening, ParamMouthForm
LEAD = round(0.03 * FPS)  # lips move slightly ahead of the sound
BLEND = 2  # frames averaged on each side: co-articulation
FADE = 12  # frames in which the camera's mouth closes around speech


def _smooth(x: float) -> float:
    x = min(1, max(0, x))
    return x * x * (3 - 2 * x)


def mouth_shapes(parameters: set[str]) -> dict[str, dict[str, float]]:
    """What each of A I U E O sets on this model: its own vowel parameters, else opening and form."""
    if {f"Param{v}" for v in VOWELS} <= parameters:
        return {v: {f"Param{v}": 1} for v in VOWELS}
    if OPEN not in parameters:
        raise ForgeError(f"the model has neither ParamA/I/U/E/O nor {OPEN}", "no-mouth", 'give the shapes in edit.json: {"mouth": {"A": {"ParamX": 1}, ...}}')
    return {v: {OPEN: a, **({"ParamMouthForm": b} if "ParamMouthForm" in parameters else {})} for v, (a, b) in FORM.items()}


def validate(spec: Any) -> None:
    """Raises on the first entry an edit cannot use."""
    def bad(message: str) -> ForgeError:
        return ForgeError(f"edit.json: {message}", "invalid-edit", "the format is in references/perform.md of the live2d-forge Skill")

    if not isinstance(spec, dict) or (unknown := set(spec) - {"speech", "events", "mouth", "note"}):
        raise bad("expected an object with speech, events and mouth" if not isinstance(spec, dict) else f"unknown keys {sorted(unknown)}")
    number = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    for i, item in enumerate(spec.get("speech", [])):
        if not (isinstance(item, list) and len(item) == 4 and number(item[0]) and number(item[1]) and item[0] < item[1]
                and isinstance(item[2], str) and item[2] and set(item[2]) <= set(VOWELS + "N") and number(item[3])):
            raise bad(f"speech[{i}] must be [start, end, letters of AIUEON, strength] with start < end, not {item}")
    for i, item in enumerate(spec.get("events", [])):
        if not (isinstance(item, dict) and number(item.get("start")) and number(item.get("end")) and item["start"] < item["end"] and isinstance(item.get("expression"), str)):
            raise bad(f"events[{i}] needs start < end and an expression name")


def apply(frames: list[dict[str, float]], spec: dict, model3: Path, parameters: set[str]) -> list[dict[str, float]]:
    """New frames; the input is left alone. Physics is not updated here."""
    validate(spec)
    speech = spec.get("speech", [])
    out = _speak(frames, speech, spec.get("mouth") or mouth_shapes(parameters)) if speech else [dict(f) for f in frames]
    for event in spec.get("events", []):
        _express(out, event, read_json(sidecar(model3, event["expression"], ".exp3.json")))
    return out


def _speak(frames: list[dict], speech: list, shapes: dict[str, dict[str, float]]) -> list[dict]:
    n = len(frames)
    target: list[tuple[str, float] | None] = [None] * n
    for start, end, letters, strength in speech:
        for i in range(max(0, round(start * FPS)), min(n, round(end * FPS))):
            target[i] = letters[min(len(letters) - 1, int((i / FPS - start) / (end - start) * len(letters)))], strength
    driven = sorted({p for letter, shape in shapes.items() if letter != "N" for p in shape})

    def value(i: int, parameter: str) -> float:
        letter, strength = (target[i] if 0 <= i < n else None) or ("N", 0)
        return strength * shapes.get(letter, {}).get(parameter, 0)

    talking = [any(0 <= k < n and target[k] is not None for k in range(i - 6, i + 7)) for i in range(n)]
    out = []
    for i, frame in enumerate(frames):
        frame = dict(frame)
        # The camera's mouth fades to closed around speech, so switching to the edited mouth never jumps.
        near = next((d for d in range(FADE + 1) if any(0 <= k < n and talking[k] for k in (i - d, i + d))), FADE + 1)
        for p in {OPEN, *driven}:
            # The take's own vowels come from VTube Studio's lip sync, which this replaces everywhere.
            vowel = p in {f"Param{v}" for v in VOWELS}
            frame[p] = 0 if talking[i] or vowel else frame.get(p, 0) * _smooth(near / FADE)
        if talking[i]:
            for p in driven:
                frame[p] = sum(value(i + LEAD + d, p) for d in range(-BLEND, BLEND + 1)) / (2 * BLEND + 1)
        for p, closed in shapes.get("N", {}).items():  # what the model sets while nobody speaks
            frame[p] = 0 if talking[i] else closed
        out.append(frame)
    return out


def _express(frames: list[dict], event: dict, expression: dict) -> None:
    start, end = event["start"], event["end"]
    fade_in, fade_out = expression.get("FadeInTime") or 0.3, expression.get("FadeOutTime") or 0.3
    items = expression.get("Parameters", [])
    open_eyes = event.get("openEyes", False)
    for i in range(max(0, int(start * FPS)), min(len(frames), int(end * FPS) + 1)):
        t, frame = i / FPS, frames[i]
        w = _smooth((t - start) / fade_in) * _smooth((end - t) / fade_out)
        if open_eyes:
            for side in "LR":
                smile, lid = f"ParamEye{side}Smile", f"ParamEye{side}Open"
                if smile in frame:
                    frame[smile] *= 1 - w
                if lid in frame:
                    frame[lid] += (max(0.95, frame[lid]) - frame[lid]) * w
        for item in items:
            name, blend = item["Id"], item.get("Blend", "Add")
            if name == OPEN:  # the mouth belongs to the speech
                continue
            now = frame.get(name, 0)
            frame[name] = now + w * item["Value"] if blend == "Add" else now * (1 + w * (item["Value"] - 1)) if blend == "Multiply" else now + w * (item["Value"] - now)
