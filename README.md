# Live2D Forge

**The Live2D toolbox for AI agents: tune models, fix mouths, record performances.**

Install it, then tell Claude Code, Codex or Cursor what you want in plain words. The agent runs the commands, looks at the
rendered result and corrects itself.

For VTubers, Live2D riggers and developers. A command-line tool, installed as an Agent Skill.

English | [简体中文](README.zh-CN.md)

![The same take as recorded, and with the mouth and expression edited](docs/images/perform.webp)

## Features

- **Tune a model**: how far it moves, meshes, deformers, keyforms, parameters, physics, expressions, textures
- **Fix the mouth**: re-time a recording to its sound and add expressions, without another take
- **Record** everything VTube Studio does, plus your microphone, then edit it and export video with a transparent background
- **Find problems**: missing files, broken data, folded meshes, restless physics
- **See it**: render any pose or close-up, compare two versions, preview live in the browser
- **Build**: rig a layered PSD, or go from a drawing to a model (experimental)

Works with `.model3.json`, `.moc3` and `.cmo3`, up to Cubism 5.0.

## Install

```sh
npx skills add shaokeyibb/live2d-forge
```

Requires [uv](https://docs.astral.sh/uv/).

## Use

Just ask your agent:

- "The head turns too far and the hair swings too long. Calm it down."
- "Check my Live2D model and show me anything that looks wrong."
- "Record me in VTube Studio, then fix my mouth and make me smile when I laugh."

Your original model is never changed: edits go into a copy.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and the [roadmap](docs/ROADMAP.md).

## License

[GPL-3.0](LICENSE). Not affiliated with Live2D Inc. Cubism Core is downloaded from Live2D on first use under
[its own license](https://www.live2d.com/eula/live2d-proprietary-software-license-agreement_en.html).

<sub>Demo: synthetic motion on Hiyori Momose. This content uses sample data owned and copyrighted by Live2D Inc. The sample data are utilized in accordance with terms and conditions set by Live2D Inc. This content itself is created at the author's sole discretion.</sub>
