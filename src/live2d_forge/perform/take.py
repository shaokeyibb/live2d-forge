"""A recorded session -> take.motion3.json + timeline.json, where time 0 is the first audio sample."""

from __future__ import annotations

import bisect
import json
import wave
from pathlib import Path
from typing import Any, Iterator

from ..errors import ForgeError


def _rows(path: Path) -> Iterator[dict]:
    if not path.is_file():
        return
    with path.open(encoding="utf-8") as file:
        for line in file:
            try:
                yield json.loads(line)
            except ValueError:  # a crash can cut the last line
                return


def _at(times: list[float], values: list[float], t: float) -> float:
    i = bisect.bisect_right(times, t)
    if i == 0:
        return values[0]
    if i == len(times):
        return values[-1]
    a, b = times[i - 1], times[i]
    return values[i - 1] + (values[i] - values[i - 1]) * (t - a) / (b - a)


def _audio_clock(session: Path, first: float) -> tuple[float, float]:
    """(wall time of the first audio sample, wall seconds per audio second). Sound cards run slightly off the PC
    clock, so wall time is fitted against samples and the motion follows the audio."""
    clock = list(_rows(session / "clock.jsonl"))
    if not clock:
        return first, 1.0
    if len(clock) < 10:
        return clock[0]["t"], 1.0
    with wave.open(str(session / "audio.wav")) as audio:
        rate = audio.getframerate()
    xs, ys = [c["sample"] / rate for c in clock], [c["t"] for c in clock]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
    return my - slope * mx, slope


def convert(session: str | Path, fps: int = 60, skip: set[str] = frozenset()) -> dict[str, Any]:
    """Writes both files into the session. `skip` leaves out parameters, e.g. physics outputs when another program
    plays the motion with its own physics; editing needs them all."""
    session = Path(session).expanduser().resolve()
    if not (session / "frames.jsonl").is_file():
        raise ForgeError(f"{session} is not a recording (no frames.jsonl)", "session-not-found", "forge record makes one")
    series: dict[str, tuple[list[float], list[float]]] = {}
    times: list[float] = []
    for row in _rows(session / "frames.jsonl"):
        if "out" not in row:
            continue
        t = row["t"]
        for name, value in row["out"].items():
            ts, vs = series.setdefault(name, ([], []))
            if ts and ts[-1] < times[-1]:  # only changes are recorded: the value held until the previous sample
                ts.append(times[-1])
                vs.append(vs[-1])
            ts.append(t)
            vs.append(value)
        times.append(t)
    if len(times) < 2:
        raise ForgeError(f"{session} holds no samples", "empty-session")
    start, rate = _audio_clock(session, times[0])
    count = int((times[-1] - start) / rate * fps)
    curves, segments, points = [], 0, 0
    for name, (ts, vs) in series.items():
        if name in skip:
            continue
        y = [round(_at(ts, vs, start + rate * f / fps), 4) for f in range(count + 1)]
        keep = [0] + [i for i in range(1, count) if not (y[i - 1] == y[i] == y[i + 1])] + [count]
        flat: list[float] = [0, y[0]]
        for i in keep[1:]:
            flat += [0, round(i / fps, 5), y[i]]
        curves.append({"Target": "Parameter", "Id": name, "Segments": flat})
        segments += len(keep) - 1
        points += len(keep)
    meta = {"Duration": count / fps, "Fps": fps, "Loop": False, "AreBeziersRestricted": True, "CurveCount": len(curves),
            "TotalSegmentCount": segments, "TotalPointCount": points, "UserDataCount": 0, "TotalUserDataSize": 0}
    motion, timeline = session / "take.motion3.json", session / "timeline.json"
    motion.write_text(json.dumps({"Version": 3, "Meta": meta, "Curves": curves}, separators=(",", ":")), encoding="utf-8")
    events = [{**e, "t": round((e["t"] - start) / rate, 3)} for e in _rows(session / "events.jsonl")]
    timeline.write_text(json.dumps({"duration": count / fps, "clockRate": rate, "events": events}, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"motion": str(motion), "timeline": str(timeline), "seconds": round(count / fps, 2), "curves": len(curves), "events": len(events), "clockRate": rate}
