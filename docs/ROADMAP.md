# Roadmap

A toolbox of separate capabilities for diagnosing, changing, building and performing Live2D models. **Its users are AI
agents.**

## Decisions

- One interface: the `forge` command, explained by one Skill. An agent has a shell, so there is no MCP server.
- JSON on stdout, stable error codes with a suggested fix, preview before writing, never overwrite the source model.
- Structured work is a list of operations that all happen or none.
- `forge` measures and shows; the agent decides. No orchestration, no built-in judge.
- Install through skills.sh (`npx skills add`). The package travels inside the Skill folder; the browser, the Cubism Core,
  the compiler and Java are downloaded when first needed.
- GPL-3.0, because forge-core links Umamo. Cubism Core is downloaded from Live2D, never committed.
- Nothing of a model that may not be redistributed enters this repository.

## Done

Diagnose, render, preview, compare; record and perform; unpack, edit, pack and diff; art and rigging from drawings.

## Open

- CI
- Automatic mouth shapes from audio (phoneme alignment)
- GPU rendering
- Testing on macOS and native Windows; recordings longer than a minute

## Known limits

- **Cubism 5.3 (moc3 version 6).** Umamo's writer misassigns the opacity of composited parts, so such a model does not survive
  a rebuild (the sample `Ren`). `tests/roundtrip_samples.py` tracks it. Builds default to 5.0, which refuses those features.
- **Colour row counts.** Umamo writes zero CountInfo 23/24 for some Cubism 4.2+ models, which the Core rejects
  (umamoorg/umamo#466, closed unmerged). forge-core corrects those two words after the bake (`withColorRowCounts`).
