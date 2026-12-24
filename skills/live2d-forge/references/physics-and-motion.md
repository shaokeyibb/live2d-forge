# Physics, expressions, motions, VTube Studio

All of these are standard Cubism JSON under `cubism/`, referenced from `cubism/<name>.model3.json`.
Write them directly. `forge pack` corrects their Meta counts and
reports unknown ids under `jsonProblems`; then verify in the runtime.

**Start from a good example.** Unpack one, the user's or a Live2D sample model, and read its
`cubism/*.physics3.json`, `*.exp3.json`, `*.motion3.json`, `*.vtube.json`: copy structure and
typical values, then adapt ids and magnitudes to your rig.

## model3.json wiring

```json
{"Version": 3,
 "FileReferences": {"Moc": "<name>.moc3", "Textures": [],
   "Physics": "<name>.physics3.json", "Pose": "<name>.pose3.json",
   "Expressions": [{"Name": "smile", "File": "expressions/smile.exp3.json"}],
   "Motions": {"Idle": [{"File": "motions/idle.motion3.json", "FadeInTime": 0.5, "FadeOutTime": 0.5}]}},
 "Groups": [{"Target": "Parameter", "Name": "EyeBlink", "Ids": ["ParamEyeLOpen", "ParamEyeROpen"]},
            {"Target": "Parameter", "Name": "LipSync", "Ids": ["ParamMouthOpenY"]}]}
```

`Moc` and `Textures` are filled by the build; every other path is relative to `cubism/`.

## Physics (physics3.json)

One `PhysicsSettings` entry per swinging group (front hair, each side lock, back hair, each ribbon,
skirt, accessories). Each has:

- `Input`: parameters that excite it, typically `ParamAngleX` (Type `X`), `ParamAngleZ` (`Angle`),
  `ParamBodyAngleX` (`X`), `ParamBodyAngleZ` (`Angle`), weights summing to ~100.
- `Vertices`: the pendulum, 2–4 points going down from the root (`Position` y grows downward).
  Root: `Mobility 1, Delay 1, Acceleration 1, Radius 0`. Lower points: `Mobility` 0.85–0.98 (less = stiffer),
  `Delay` 0.6–0.9 (less = more lag), `Acceleration` 1–2.5 (more = snappier), `Radius` = segment length.
- `Output`: parameters it drives (the hair/ribbon sway parameters you bound to warps), `Type Angle`,
  `VertexIndex` ≥ 1 (lower vertices swing more), `Scale` maps the pendulum angle onto the parameter.
- `Normalization`: input position/angle ranges (min/default/max), usually ±10.

Create a dedicated output parameter per group (e.g. `ParamHairSideL`) and bind its warp; never drive
a tracking parameter from physics. Verify with `forge check`: no `physics-invalid` and no `physics-restless` finding, and
a swing large enough to read on screen — then `forge play` to look at it.

## Expressions (exp3.json)

```json
{"Type": "Live2D Expression", "FadeInTime": 0.5, "FadeOutTime": 0.5,
 "Parameters": [{"Id": "ParamEyeLSmile", "Value": 1, "Blend": "Add"},
                {"Id": "ParamCheek", "Value": 1, "Blend": "Overwrite"}]}
```

`Add` offsets the tracked value (smiles, brow moods), `Multiply` scales it (e.g. 0 to suppress eye
opening), `Overwrite` replaces it (toggles: blush, tears, accessories). Toggle-style parts (tears,
symbols, hats) get their own 0..1 parameter driving part opacity or a warp, switched by an expression.
Check each with `forge render --expression NAME`; an expression should read at a glance.

## Motions (motion3.json)

Curves per parameter (`Target: "Parameter"`), part opacity (`"PartOpacity"`) or model opacity
(`"Model"`, Id `Opacity`). `Segments` is a flat list: first point `t, v`, then per segment a type and
its points — `0` linear `t v`, `1` bezier `t1 v1 t2 v2 t v`, `2` stepped `t v`, `3` inverse stepped `t v`.
Meta counts are computed by `forge pack`. Make idle motions loop (`Loop: true`, last value =
first value) with breath and small head/body sway; sample them with `forge render --motion NAME --time T`.

## Pose groups (pose3.json)

For mutually exclusive part sets (arm A / arm B): `{"Type": "Live2D Pose", "Groups": [[{"Id": "PartArmA",
"Link": []}, {"Id": "PartArmB", "Link": []}]]}`; the first visible part of each group wins.

## VTube Studio (.vtube.json)

Copy a reference's `.vtube.json` and adapt: `FileReferences.Model` = `<name>.model3.json`;
`ParameterSettings` map VTS tracking inputs (`FaceAngleX`, `FaceAngleY`, `FaceAngleZ`, `EyeOpenLeft`,
`EyeOpenRight`, `EyeLeftX`, `EyeLeftY`, `MouthSmile`, `MouthOpen`, `Brows`, `FacePositionX` …) onto your
parameters with input/output ranges; `Hotkeys` toggle expressions (`ToggleExpression`, `File`) and
trigger motions. Keep it next to the model3.json in `cubism/` so the build carries it.
