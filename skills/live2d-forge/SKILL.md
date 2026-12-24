---
name: live2d-forge
description: Look at, diagnose, change, build and perform Live2D Cubism models with the bundled forge command. Use to find out why a model looks or moves wrong, render poses or animations, tune how far things move, reshape meshes, edit deformers, keyforms, parameters, physics, expressions and textures of a .model3.json, .moc3 or .cmo3, rig a layered PSD, make a model from a drawing, record VTube Studio past its 60-second limit, or fix the mouth and add expressions in a recording and export video with a transparent background.
license: GPL-3.0-only
---

# Live2D Forge

You cannot see a Live2D model by reading its files. `forge` renders and measures it in the official runtime; work from
what it shows, not from parameter names.

## Run it

Needs [uv](https://docs.astral.sh/uv/). The package is in this Skill's folder:

```sh
uvx --from SKILL_DIR/live2d_forge-0.3.0-py3-none-any.whl forge doctor
```

Replace `SKILL_DIR` with the absolute path of the folder holding this file. Below, `forge` stands for everything up to
and including `forge`. Run `doctor` first: it downloads Chromium and, from Live2D, the proprietary Cubism Core (tell
the user: [Live2D's licence](https://www.live2d.com/eula/live2d-proprietary-software-license-agreement_en.html)
applies). It then lists what is missing with the fix. Only `renderer` must be ok; the rest is per feature.
The first `unpack` also downloads the compiler and, without Java 21 or newer, a private copy of Java.

- stdout is one JSON object; progress is on stderr.
- Exit status: 0 done, 1 failed, 2 wrong usage, 3 `check` found errors, or `compare` or `diff` found a
  difference (which you may have wanted).
- A failure is `{"error": {"code", "message", "fix"}}`. Do what `fix` says.
- `MODEL` is a `.model3.json` or a folder that holds one. Only `edit` and `pack` write, and only in an unpacked project.
- `forge COMMAND --help` lists every option.

## Look at a model

```sh
forge inspect MODEL                                              # parameters with ranges, files, expressions, motions
forge render MODEL -o out.png --set ParamAngleX=20 --settle 1    # --settle runs physics first
forge render MODEL -o out.png --expression NAME --background '#d9d9d9'
forge sweep MODEL ParamAngleX -o sheet.png                       # one parameter across its range
forge play MODEL -o DIR --trace MOTION                           # with physics; read the strip_*.png sheets
```

Open the image after rendering. The whole canvas is small on screen, so judge faces and joints with `--region X,Y,W,H`
in canvas pixels; `forge drawables MODEL` gives the box of every part. `forge view MODEL` serves a live page
for the user, with expressions, motions, close-ups, backgrounds and every parameter: run it in the background and give them the `url`.
`inspect` lists expressions and motions under `files`, those the manifest does not name under `unlisted`; both work by name.

## Find what is wrong

1. `forge check MODEL`. Fix `error` findings. Every `warning` is a place to look: Live2D's own samples have some.
2. For `folded-triangles`, render that parameter at that value, close up on that drawable. Hidden or tiny folds are harmless.
3. `physics-overrides`: the listed motions or expressions animate a parameter that physics then replaces.
4. `physics-restless`: `forge play` and watch whether it swings on too long.
5. `wrong-meta-count`: write the `expected` numbers into the file's `Meta`.

Fix it as below, then prove the change: `forge compare OLD NEW -o heat.png` shows what moved, and what should not have.

## Change it

`forge unpack MODEL -o PROJECT`, `forge edit PROJECT ops.json`, `forge pack PROJECT -o NEW_MODEL`. The source stays as it is.
This reaches everything: how far a parameter moves things, meshes, deformers, keyforms, new parameters, masks, textures,
physics, expressions and motions. Read [references/edit.md](references/edit.md) first; it has the operations and recipes.

Rigging more than a small fix: [references/rigging.md](references/rigging.md). Physics, expressions, motions, VTube Studio
settings: [references/physics-and-motion.md](references/physics-and-motion.md).

## Build one

From a layered PSD: `forge unpack ART.psd -o PROJECT`, `forge art to_puppet`, then rig. From nothing: read
[references/workflow.md](references/workflow.md), which leads through art, rig and physics, and names what the user approves.
Before calling a model finished, have it reviewed as in [references/review.md](references/review.md).

Tested on Linux and WSL2; macOS is untested.

## Perform

Record VTube Studio, edit the mouth and expressions as data, and export frames or video with alpha. Read
[references/perform.md](references/perform.md) before starting. Never start a microphone recording the user did not ask for.
