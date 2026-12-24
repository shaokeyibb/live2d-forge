"""Editing a take: the timing rules without a browser, then a whole session rendered on a sample model."""

import asyncio
import json
import wave

import pytest
from PIL import Image

from live2d_forge import player
from live2d_forge.cubismjson import sample_motion
from live2d_forge.errors import ForgeError
from live2d_forge.perform import edit
from live2d_forge.viewer import Viewer

FORM_RIG = {"ParamMouthOpenY", "ParamMouthForm"}
VOWEL_RIG = {"ParamMouthOpenY", *(f"Param{v}" for v in "AIUEO")}


@pytest.mark.parametrize("rig, opening", [(FORM_RIG, "ParamMouthOpenY"), (VOWEL_RIG, "ParamA")])
def test_speech_replaces_the_camera_mouth_without_jumps(tmp_path, rig, opening):
    take = [{**dict.fromkeys(rig, 0.0), "ParamMouthOpenY": 0.4} for _ in range(180)]
    out = edit.apply(take, {"speech": [[1, 1.5, "A", 0.8], [1.5, 2, "N", 0]]}, tmp_path, rig)
    assert out[0]["ParamMouthOpenY"] == 0.4 and out[75][opening] == pytest.approx(0.8)
    assert out[110][opening] == 0  # N is closed although the camera saw an open mouth
    assert max(abs(a[p] - b[p]) for a, b in zip(out, out[1:]) for p in rig) < 0.2
    assert take[75]["ParamMouthOpenY"] == 0.4


def test_expression_fades_and_blends(tmp_path):
    (tmp_path / "m.model3.json").write_text('{"FileReferences": {}}')
    items = [{"Id": "Add", "Value": 1, "Blend": "Add"}, {"Id": "Mul", "Value": 0.5, "Blend": "Multiply"}, {"Id": "Set", "Value": 9, "Blend": "Overwrite"}]
    (tmp_path / "happy.exp3.json").write_text(json.dumps({"FadeInTime": 0.5, "FadeOutTime": 0.5, "Parameters": items}))
    take = [{"Add": 1.0, "Mul": 2.0, "Set": 3.0} for _ in range(240)]
    out = edit.apply(take, {"events": [{"start": 1, "end": 3, "expression": "happy"}]}, tmp_path / "m.model3.json", set(take[0]))
    assert out[30] == out[60] == out[200] == take[0]
    assert out[120] == {"Add": 2, "Mul": 1, "Set": 9}
    assert out[75] == pytest.approx({"Add": 1.5, "Mul": 1.5, "Set": 6})


@pytest.mark.parametrize("spec", [[], {"speach": []}, {"speech": [[2, 1, "A", 1]]}, {"speech": [[1, 2, "Q", 1]]}, {"events": [{"start": 1, "end": 2}]}])
def test_bad_edits_are_refused(tmp_path, spec):
    with pytest.raises(ForgeError) as error:
        edit.apply([{}], spec, tmp_path, FORM_RIG)
    assert error.value.code == "invalid-edit"


def test_sampled_motion_matches_the_official_player(samples):
    model = samples / "Haru"
    data = json.loads((model / "motions/haru_g_idle.motion3.json").read_text())

    async def values(t):
        async with Viewer() as viewer:
            page = await viewer.open_page(model)
            url = "/".join(["/fs", viewer._server.token, str(model / "motions/haru_g_idle.motion3.json").lstrip("/")])
            await viewer.call(page, "render", {"reset": True, "motion": url, "motionTime": t, "width": 8, "height": 8})
            return {p["id"]: p["value"] for p in await viewer.call(page, "parameters")}

    for t in (1.0, 3.7):
        ours, theirs = sample_motion(data, 10, 60)[round(t * 10)], asyncio.run(values(t))
        assert ours and all(theirs[k] == pytest.approx(v, abs=2e-3) for k, v in ours.items() if k in theirs)


def test_session_to_video(samples, tmp_path, forge):
    """Frames, physics and sound from a take that holds the head still while the edit speaks."""
    session = tmp_path / "session"
    session.mkdir()
    rows = [{"t": 100 + i / 60, "out": {"ParamAngleX": 10.0, "ParamMouthOpenY": 0.0} if i == 0 else {"ParamAngleY": float(i % 2)}} for i in range(63)]
    (session / "frames.jsonl").write_text("\n".join(map(json.dumps, rows)) + '\n{"t": 1')  # a crash cut the last line
    (session / "events.jsonl").write_text("")
    (session / "edit.json").write_text(json.dumps({"speech": [[0.2, 0.8, "A", 1]]}))
    with wave.open(str(session / "audio.wav"), "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", ""))
        audio.writeframes(bytes(8000))  # half a second: must not shorten the video
    status, result = forge("perform", samples / "Hiyori", session, "-o", tmp_path / "frames", "--fps", 10, "--size", "90x120", "--video", tmp_path / "out.mov")
    if result.get("error", {}).get("code") == "ffmpeg-missing":
        pytest.skip("needs ffmpeg")
    assert (status, result["frames"]) == (0, 10)
    images = [Image.open(tmp_path / f"frames/{i:05d}.png").tobytes() for i in range(10)]
    assert images[5] != images[0]
    assert (tmp_path / "out.mov").stat().st_size > 1000
    status, result = forge("perform", samples / "Hiyori", session, "-o", tmp_path / "at", "--at", 0.5, "--size", "90x120")
    assert Image.open(result["files"][0]).tobytes() == images[5]


def test_physics_follows_the_input(samples):
    async def run():
        async with Viewer() as viewer:
            return await player.simulate(viewer, samples / "Hiyori", [{"ParamAngleX": 30 * (i > 5)} for i in range(60)], 60)

    frames = asyncio.run(run())
    moved = [k for k in frames[0] if max(f[k] for f in frames) - min(f[k] for f in frames) > 0.01]
    assert moved and all(abs(frames[5][k] - frames[0][k]) < 1e-3 for k in moved)
