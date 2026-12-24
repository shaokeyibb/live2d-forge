# Contributing

Needs [uv](https://docs.astral.sh/uv/) and Node.js 20.19 or newer (it builds the viewer page). JDK 21 only to change `forge-core`.

```sh
git submodule update --init vendor/CubismWebFramework             # rendering
git submodule update --init --checkout refs/cubism-web-samples    # sample models for the tests
git submodule update --init vendor/umamo                          # only to build forge-core
uv run forge doctor
uv run --all-extras pytest
uv run python tools/bundle.py                                     # after changing src/ or viewer/

(cd forge-core && ./gradlew installDist) && uv run python tools/core.py     # after changing forge-core/, then bundle.py
```

`npx skills add` copies only a Skill's folder, so `tools/bundle.py` puts the built package into
`skills/live2d-forge/`. A test fails when it is out of date. The compiler is too large for that: the package downloads
`forge-core/dist/*.zip` from this repository by its checksum, so never delete a published one.

| Folder | Contents |
|---|---|
| `src/live2d_forge/` | The library and the `forge` command |
| `viewer/` | The page that renders, on the official Cubism SDK for Web |
| `skills/live2d-forge/` | The Skill people install: instructions, methodology and the package |
| `forge-core/` | Kotlin: moc3 / cmo3 / PSD import, build, diff, rig operations (through [Umamo](https://github.com/umamoorg/umamo)) |
| `tools/` | Development scripts |

Never commit the Cubism Core, or anything from a model you may not redistribute: no files, renders, ids or numbers
measured on it. Use the Live2D sample models for tests and examples.
