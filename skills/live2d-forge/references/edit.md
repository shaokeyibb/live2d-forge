# Changing a model

```sh
forge unpack MODEL -o PROJECT          # the source is never touched
forge rig PROJECT                      # parameters, parts and how many things each parameter moves
forge drawables MODEL --at X,Y         # what is at this canvas pixel, smallest first
forge rig PROJECT NAME...              # one drawable, deformer, part or parameter: keys, parents, children, masks, glue
forge edit PROJECT ops.json            # operations below; all of them happen, or none
forge pack PROJECT -o NEW_MODEL        # a new folder with every file the model came with
forge sweep NEW_MODEL PARAM --region X,Y,W,H -o s.png --reference MODEL    # new above, old below
forge check NEW_MODEL                  # run it on the old model too: some findings were there before
```

Find the ids by looking: names are often only `ArtMesh12`. Ask `forge rig` for the parameter that moves the thing (hair ribbons:
the ribbon sway) or for its part, or cut out a picture with `forge texture PROJECT ArtMesh12 -o p.png`. Left and right are the
character's: `ParamEyeLOpen` is the eye on the viewer's right.
Change one thing, pack, look, continue. `forge pack` without `-o` writes `PROJECT/build`, and every other command takes the
PROJECT in place of a model. To be able to go back, copy the project first.

Physics, expressions, motions and `.vtube.json` are plain JSON in `PROJECT/cubism/`: edit them directly
([physics-and-motion.md](physics-and-motion.md)). A `.cmo3` from the Cubism Editor can be unpacked too, and `forge pack --cmo3`
writes one. If the user has the `.cmo3`, start from that: it keeps more than a `.moc3` does.

## Operations

`targets`, `owner` and the like take ids or unique names. All positions are canvas pixels of the rest pose, y down.

| Operation | What it does |
|---|---|
| `{"op": "amplify", "parameter": "ParamAngleX", "factor": 0.8}` | everything the parameter moves goes 80 % as far; the rest pose stays. `"targets"` limits it |
| `{"op": "shape", "targets": [...], "ops": [...]}` | change the rest shape of drawables: larger eyes, a moved ribbon |
| `{"op": "keyforms", "targets": [...], "keyforms": [{"at": {"ParamEyeLOpen": 0}, "ops": [...]}]}` | write the shape of drawables or warps at keys, starting from rest. An `at` matches every cell it fits. **Cells nothing matches are reset to rest**; with `"add": true` the ops go on top of the present shapes and the others stay |
| `{"op": "parameter", "id": "ParamX", "name": "X", "min": 0, "max": 1, "default": 0}` | create or change a parameter |
| `{"op": "bind", "owner": "...", "parameter": "..."}` | keys at min, default and max, all equal to the present shape |
| `{"op": "add_key", "owner": "...", "parameter": "...", "value": 15}` | one more key with the interpolated shape |
| `{"op": "remove_key", "owner": "...", "parameter": "...", "index": 1}` | |
| `{"op": "create_warp", "targets": [...], "id": "Warp_X", "rows": 3, "columns": 3, "margin": 10}` | a warp deformer around them |
| `{"op": "create_rotation", "targets": [...], "id": "Rot_X", "pivot": [x, y]}` | a rotation deformer |
| `{"op": "reparent", "child": "...", "parent": "..."}` | `null` for no parent; nothing moves |
| `{"op": "mirror_keyforms", "source": "Warp_EyeL", "target": "Warp_EyeR", "parameterMap": {"ParamEyeLOpen": "ParamEyeROpen"}, "flip": ["ParamAngleX"]}` | author one side, mirror it |
| `{"op": "head_turn", "regions": [{"warp": "...", "depth": 1.4, "curvature": 0}], "center": [x, y], "radius": [rx, ry]}` | perspective head turn, see [rigging.md](rigging.md) §8 |
| `{"op": "face_xy", "warp": "...", "angle": 10, "depth": 1.15}` | a first AngleX x AngleY turn of one face warp |
| `{"op": "skin", "drawable": "...", "joints": [[x, y], ...]}` | a long strand becomes a chain of rotations; or `"root": [x, y], "segments": 4` |
| `{"op": "glue", "meshA": "...", "meshB": "...", "tolerance": 2, "weight": 0.5}`, `unglue` | weld a seam |
| `{"op": "mask", "targets": ["iris"], "by": ["eye_white"]}` | clip; an empty `by` removes it |
| `{"op": "opacity", "targets": ["hat"], "parameter": "ParamHat", "keys": [[0, 0], [1, 1]]}` | fade with a parameter: `[parameter value, opacity]` |
| `{"op": "texture", "target": "...", "png": "p.png"}` | put a repainted piece back |
| `{"op": "add_layers", "layers": [{"png": "hat.png", "name": "hat", "at": [x, y], "part": "PartHead", "parent": "Warp_Head", "drawOrder": 700}]}` | new drawables; `"like"` copies opacity and blending of another |
| `{"op": "rename", "target": "...", "name": "..."}` | |
| `{"op": "set", "path": "deformers/Rot_X/geometry/cells/2/angle", "value": 12}` | one plain value of `PROJECT/puppet/model/puppet.json` |
| `{"op": "array", "path": "drawables/ArtMesh1/mesh/uvs", "values": [[u, v], ...]}` | one bulk array; read it with `forge rig PROJECT --array PATH` |

Shape `ops`, applied in order:

| Type | Fields |
|---|---|
| `translate` | `dx`, `dy` |
| `scale` | `center`, `sx`, `sy` |
| `bend` | `root`, `tip`, `angle`, `power`: from the root, more at the tip. Hair, ears, tails |
| `shift_curve` | `from`, `to`, `weight`: columns slide from one curve to another. A lash onto the closed lid |
| `squash` | `curve`, `factor`: collapse onto a curve, 0 = on it. Eye white, lips |
| `jaw` | `y0`, `y1`, `dy`: drop what is below y0, eased in down to y1 |
| `remap_x`, `remap_y` | `map`: `[[from, to], ...]`: stretch one span or close a gap |

Curves are lists of `[x, y]`. `forge rig PROJECT eye_white --edge bottom --fit 2` gives the lid line a blink closes on.

## Recipes

- **Head turns too far, hair swings too little**: `amplify`. For hair, find the physics output parameter that moves it first.
  How long it swings is physics, not shape: change `Delay`, `Mobility` or `Radius` in the physics file. `amplify` leaves physics alone: hair driven by the same head turn swings as before.
- **Wink, or any new face from what exists**: no new parameter. Write `PROJECT/cubism/wink.exp3.json` that sets
  `ParamEyeLOpen` to 0 (`"Blend": "Multiply", "Value": 0`) and name it in the `.model3.json` there.
- **Eyes larger**: `shape` with one `scale` about the eye's centre on everything of that eye: white, iris, lashes, highlights,
  folds. Then look at the blink: keyforms are offsets, so a scaled eye may need its closed keys written again.
- **New toggle** (glasses, blush): `add_layers`, `parameter` 0..1, `opacity`. Then an `.exp3.json` in `cubism/`
  that sets the parameter, named in the `.model3.json` there.
- **Recolour or repaint**: `forge texture`, repaint with an image tool, or for a plain change of hue with a script
  (`uv run --with pillow --with numpy python recolour.py`), **at the same size and place**, operation
  `texture`. `sharedWith` lists drawables that show the same pixels and change too.
- **A seam opens in motion**: `glue` the two meshes, or put both under the deformer that moves one of them.

## Limits

- Cubism 5.3 features (part compositing) do not survive a rebuild, and 5.3 files (moc3 version 6) are not reliable. Pack with
  `--target 5.0`; it refuses what 5.0 cannot hold. VTube Studio loads 5.0.
- Parts and drawables hidden in the editor are left out, as the editor does; `--keep-hidden` keeps them. `hiddenLeftOut` lists them.
- Rebuilding is lossless for what a `.moc3` holds, but that is not everything a `.cmo3` holds: layers and guides are gone.
- Only change a model the user may change. Many models are licensed against modification: ask when it is not theirs.
