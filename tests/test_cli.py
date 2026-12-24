"""The command line against Live2D's own sample models."""

import json
import shutil

import pytest
from PIL import Image


def codes(result):
    return {f["code"] for f in result["findings"]}


@pytest.fixture
def copy(samples, tmp_path):
    shutil.copytree(samples / "Hiyori", tmp_path / "Hiyori")
    return tmp_path / "Hiyori"


def edit_json(path, change):
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_check_accepts_a_good_model_and_leaves_it_alone(copy, forge):
    before = {p: p.stat().st_mtime_ns for p in copy.rglob("*")}
    status, result = forge("check", copy)
    assert (status, result["errors"]) == (0, 0)
    assert before == {p: p.stat().st_mtime_ns for p in copy.rglob("*")}


def test_check_finds_planted_defects(copy, forge):
    motion = next((copy / "motions").glob("*.motion3.json"))
    edit_json(motion, lambda d: d["Meta"].update(CurveCount=1))
    edit_json(copy / "Hiyori.physics3.json", lambda d: d["PhysicsSettings"][0]["Output"][0].update(VertexIndex=99))
    edit_json(copy / "Hiyori.model3.json", lambda d: d["FileReferences"].update(Expressions=[{"Name": "gone", "File": "gone.exp3.json"}]))
    status, result = forge("check", copy)
    assert status == 3
    assert {"wrong-meta-count", "invalid-json", "file-missing"} <= codes(result)
    wrong = next(f for f in result["findings"] if f["code"] == "wrong-meta-count")
    assert wrong["file"].endswith(motion.name) and wrong["expected"]["CurveCount"] > 1


def test_check_reports_a_missing_texture_without_the_runtime(copy, forge):
    next(copy.rglob("texture_00.png")).unlink()
    status, result = forge("check", copy)
    assert (status, codes(result), result["checked"]) == (3, {"file-missing"}, ["files"])


def test_render_is_repeatable_and_framed(samples, tmp_path, forge):
    first, second = tmp_path / "a.png", tmp_path / "b.png"
    for out in (first, second):
        assert forge("render", samples / "Haru", "-o", out, "--set", "ParamAngleX=20", "--settle", 0.5, "--expression", "F05", "--size", "200x300")[0] == 0
    assert first.read_bytes() == second.read_bytes()
    image = Image.open(first)
    assert image.size == (200, 300) and image.getextrema()[3] == (0, 255)


@pytest.mark.parametrize("arguments, code", [
    (["--set", "Nope=1"], "unknown-parameter"),
    (["--expression", "nope"], "unknown-expression"),
    (["--region=0,0,0,5"], "invalid-region"),
])
def test_errors_have_a_stable_code(samples, tmp_path, forge, arguments, code):
    status, result = forge("render", samples / "Haru", "-o", tmp_path / "x.png", *arguments)
    assert (status, result["error"]["code"]) == (1, code)
    assert not (tmp_path / "x.png").exists()


def test_missing_model_and_wrong_usage(tmp_path, forge):
    assert forge("inspect", tmp_path)[1]["error"]["code"] == "model-not-found"
    assert forge("render", tmp_path)[0] == 2


def test_compare_tells_same_from_different(samples, forge):
    assert forge("compare", samples / "Haru", samples / "Haru", "--size", 200)[0] == 0
    assert forge("compare", samples / "Haru", samples / "Mark", "--size", 200)[0] == 3


def test_compare_zooms_and_shows_an_expression(samples, tmp_path, forge):
    haru = samples / "Haru"
    assert forge("compare", haru, haru, "--expression", "F05", "--region=800,300,800,800", "-o", tmp_path / "h.png")[0] == 0
    status, result = forge("compare", haru, haru, "--expression", "nope")
    assert (status, result["error"]["code"]) == (1, "unknown-expression")
