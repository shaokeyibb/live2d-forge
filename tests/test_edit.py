"""Unpack, edit and pack, judged by what the official runtime then shows. Uses Live2D's own sample models."""

import json

import numpy as np
import pytest
from PIL import Image


@pytest.fixture
def project(samples, tmp_path, forge):
    assert forge("unpack", samples / "Hiyori", "-o", tmp_path / "p")[0] == 0
    return tmp_path / "p"


def edit(forge, project, *operations):
    return forge("edit", project, json.dumps(operations))


def boxes(forge, model, *arguments):
    return {d["id"]: d["bbox"] for d in forge("drawables", model, *arguments)[1]["drawables"]}


def snapshot(project):
    return {p.relative_to(project): p.read_bytes() for p in (project / "puppet").rglob("*") if p.is_file()}


@pytest.mark.parametrize("name", ["Hiyori", "Haru", "Mao", "Natori", "Wanko"])
def test_untouched_model_survives(name, samples, tmp_path, forge):
    assert forge("unpack", samples / name, "-o", tmp_path / "p")[0] == 0
    status, packed = forge("pack", tmp_path / "p", "-o", tmp_path / "out")
    assert status == 0, packed
    assert forge("diff", samples / name, tmp_path / "out") == (0, {"identical": True, "lines": []})
    status, report = forge("compare", samples / name, tmp_path / "out", *([] if name == "Wanko" else ["--set", "ParamAngleX=30", "--set", "ParamAngleY=-20"]))
    assert report["fractionOverThreshold"] < 5e-3
    before, after = ({f.relative_to(d).as_posix() for f in d.rglob("*") if f.is_file()} for d in (samples / name, tmp_path / "out"))
    assert {f for f in before - after if not f.endswith((".cdi3.json", ".moc3"))} == set()


def test_files_the_manifest_does_not_name_are_kept(samples, tmp_path, forge):
    import shutil

    source = tmp_path / "model"
    shutil.copytree(samples / "Hiyori", source)
    (source / "Hiyori.model3.json").rename(source / "My Model.model3.json")
    (source / "smile.exp3.json").write_text('{"Type": "Live2D Expression", "Parameters": []}')
    (source / "My Model.vtube.json").write_text('{"FileReferences": {"Model": "My Model.model3.json"}}')
    assert forge("unpack", source, "-o", tmp_path / "p")[0] == 0
    status, packed = forge("pack", tmp_path / "p", "-o", tmp_path / "out")
    assert status == 0 and packed["model3"].endswith("/My Model.model3.json")
    assert (tmp_path / "out/smile.exp3.json").is_file() and (tmp_path / "out/My Model.vtube.json").is_file()


def test_shape_moves_only_its_target(project, forge):
    forge("pack", project)
    before = boxes(forge, project)
    glued = set(forge("rig", project, "ArtMesh7")[1]["ArtMesh7"]["glued"])
    assert edit(forge, project, {"op": "shape", "targets": ["ArtMesh7"], "ops": [{"type": "translate", "dx": 30, "dy": -20}]})[0] == 0
    forge("pack", project)
    after = boxes(forge, project)
    assert np.allclose(np.subtract(after["ArtMesh7"], before["ArtMesh7"]), [30, -20, 30, -20], atol=1)
    assert all(np.allclose(before[i], after[i], atol=0.1) for i in before if before[i] and i not in {"ArtMesh7", *glued})


def test_amplify_scales_motion_and_keeps_rest(project, forge):
    forge("pack", project)
    turned = ("--set", "ParamAngleX=30")
    rest, before = boxes(forge, project), boxes(forge, project, *turned)
    status, result = edit(forge, project, {"op": "amplify", "parameter": "ParamAngleX", "factor": 0.5})
    assert status == 0 and result["results"][0]
    forge("pack", project)
    assert all(np.allclose(a, b, atol=0.1) for a, b in zip(rest.values(), boxes(forge, project).values()) if a)
    after = boxes(forge, project, *turned)
    moved = [i for i in rest if rest[i] and abs(before[i][0] - rest[i][0]) > 40]
    ratios = [(after[i][0] - rest[i][0]) / (before[i][0] - rest[i][0]) for i in moved]
    assert moved and 0.4 < np.median(ratios) < 0.6


def test_new_parameter_drives_a_new_warp(project, forge):
    status, _ = edit(
        forge, project,
        {"op": "parameter", "id": "ParamBrowHop", "min": 0, "max": 1, "default": 0},
        {"op": "create_warp", "targets": ["ArtMesh7", "ArtMesh8"], "id": "Warp_Brows", "rows": 2, "columns": 2},
        {"op": "bind", "owner": "Warp_Brows", "parameter": "ParamBrowHop"},
        {"op": "keyforms", "targets": ["Warp_Brows"], "keyforms": [{"at": {"ParamBrowHop": 1}, "ops": [{"type": "translate", "dy": -50}]}]},
    )
    assert status == 0
    detail = forge("rig", project, "Warp_Brows", "ParamBrowHop")[1]
    assert detail["Warp_Brows"]["children"] and [m["id"] for m in detail["ParamBrowHop"]["moves"]] == ["Warp_Brows"]
    assert forge("pack", project)[0] == 0
    rest, up = boxes(forge, project), boxes(forge, project, "--set", "ParamBrowHop=1")
    for brow in ("ArtMesh7", "ArtMesh8"):
        assert np.allclose(np.subtract(up[brow], rest[brow]), [0, -50, 0, -50], atol=1.5)


def test_texture_piece_goes_back_where_it_was(project, tmp_path, forge):
    page = lambda: [np.asarray(Image.open(p)).astype(int) for p in sorted((project / "puppet/textures").glob("*.png"))]
    before = page()
    status, cut = forge("texture", project, "ArtMesh7", "-o", tmp_path / "brow.png")
    assert status == 0
    assert edit(forge, project, {"op": "texture", "target": "ArtMesh7", "png": str(tmp_path / "brow.png")})[0] == 0
    assert all((a == b).all() for a, b in zip(before, page()))  # unchanged piece, unchanged page
    piece = np.asarray(Image.open(tmp_path / "brow.png")).copy()
    piece[..., :3] = piece[..., 3:] // 255 * [255, 0, 0]
    Image.fromarray(piece).save(tmp_path / "red.png")
    assert edit(forge, project, {"op": "texture", "target": "ArtMesh7", "png": str(tmp_path / "red.png")})[0] == 0
    ys, xs = np.nonzero((np.abs(page()[cut["page"]] - before[cut["page"]]) > 0).any(2))
    x, y, (w, h) = *cut["at"], cut["size"]
    assert len(xs) and x <= xs.min() and xs.max() < x + w and y <= ys.min() and ys.max() < y + h


def test_new_layer_is_a_toggle(project, tmp_path, forge):
    Image.new("RGBA", (200, 200), (0, 255, 0, 255)).save(tmp_path / "patch.png")
    status, result = edit(forge, project, {"op": "add_layers", "layers": [
        {"png": str(tmp_path / "patch.png"), "name": "patch", "at": [100, 100], "part": "PartBrow", "drawOrder": 900}]},
        {"op": "parameter", "id": "ParamPatch"}, {"op": "opacity", "targets": ["patch"], "parameter": "ParamPatch", "keys": [[0, 0], [1, 1]]})
    assert status == 0, result
    assert forge("pack", project)[0] == 0
    for value, colour in ((0, (0, 0, 0, 0)), (1, (0, 255, 0, 255))):
        assert forge("render", project, "-o", tmp_path / "r.png", "--region=100,100,200,200", "--size", 64, "--set", f"ParamPatch={value}")[0] == 0
        assert Image.open(tmp_path / "r.png").getpixel((32, 32)) == colour


@pytest.mark.parametrize("bad, code", [
    ({"op": "nonsense"}, "bad-operation"),
    ({"op": "shape", "targets": ["Nobody"], "ops": []}, "unknown-object"),
    ({"op": "shape", "targets": ["ArtMesh7"], "ops": [{"type": "translate", "dx": "wide"}]}, "bad-operation"),
    ({"op": "keyforms", "targets": ["ArtMesh7"], "keyforms": [{"at": {"ParamAngleX": 7}, "ops": []}]}, "no-such-key"),
    ({"op": "reparent", "child": "ArtMesh7", "parent": "Nobody"}, "bad-operation"),
    ({"op": "mask", "targets": ["ArtMesh7"]}, "bad-operation"),
])
def test_a_failed_edit_changes_nothing(project, forge, bad, code):
    before = snapshot(project)
    status, result = edit(forge, project, {"op": "shape", "targets": ["ArtMesh7"], "ops": [{"type": "translate", "dx": 9}]}, bad)
    assert (status, result["error"]["code"]) == (1, code)
    assert "operation 1" in result["error"]["message"]
    assert snapshot(project) == before and not list(project.glob(".edit-*"))


def test_unpack_and_pack_never_overwrite(samples, project, tmp_path, forge):
    assert forge("unpack", samples / "Haru", "-o", project)[1]["error"]["code"] == "folder-not-empty"
    assert forge("pack", project, "-o", samples / "Haru")[1]["error"]["code"] == "folder-not-empty"


def test_drawings_become_a_model(tmp_path, forge):
    """A drawing cut in two parts: placed, meshed, rigged, packed, and equal to the drawing at rest."""
    master = Image.new("RGBA", (600, 800))
    body, head = Image.new("RGBA", (200, 300), (40, 80, 200, 255)), Image.new("RGBA", (240, 240), (240, 200, 180, 255))
    master.paste(body, (200, 400))
    master.paste(head, (180, 180))
    for name, image in (("master", master), ("body", body), ("head", head)):
        image.save(tmp_path / f"{name}.png")
    project = tmp_path / "p"
    art = lambda operation, **arguments: forge("art", operation, json.dumps(arguments))
    assert art("new_project", project=str(project), character="c", master_path=str(tmp_path / "master.png"))[0] == 0
    for order, (name, box) in enumerate({"body": [200, 400, 200, 300], "head": [180, 180, 240, 240]}.items()):
        assert art("place_part", project=str(project), character="c", part_path=str(tmp_path / f"{name}.png"), box=box, name=name, group=f"{name}_part", order=order)[0] == 0
    status, made = art("to_puppet", project=str(project), character="c")
    assert status == 0, made
    assert forge("pack", project)[0] == 0  # nothing rigged yet
    status, made = edit(
        forge, project,
        {"op": "create_rotation", "targets": ["head"], "pivot": [300, 420], "id": "Rot_Head"},
        {"op": "bind", "owner": "Rot_Head", "parameter": "ParamAngleZ"},
        {"op": "set", "path": "deformers/Rot_Head/geometry/cells/2/angle", "value": 20},
    )
    assert status == 0, made
    assert forge("pack", project)[0] == 0
    status, report = forge("qa", project)
    assert status == 0 and report["rest"]["coverage"] > 0.999 and report["rest"]["mismatchFraction"] < 0.01
    rest, tilted = boxes(forge, project), boxes(forge, project, "--set", "ParamAngleZ=30")
    assert sum(not np.allclose(rest[i], tilted[i], atol=1) for i in rest) == 1
