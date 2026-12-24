# Perform

Record a VTube Studio performance, edit it as data, render it as video frames with alpha.

1. `forge record` records parameters, hotkeys, expressions and the microphone, with no length limit. Stop with Enter,
   Ctrl+C, or `forge record --stop` from another terminal. `--list-mics` lists the devices for `--mic`. From WSL2 it
   runs under Windows Python, because VTube Studio's localhost port is unreachable from WSL2.
2. `forge take SESSION` writes `take.motion3.json` and `timeline.json` (`perform` does it when they are missing). Time 0
   is the first audio sample, and sound card drift is corrected.
3. Write `SESSION/edit.json` (below).
4. `forge perform MODEL SESSION -o DIR --at 1.2,3.4` renders only those times: check key frames first. `--raw` renders
   the unedited take. `--region` frames a close-up in canvas pixels.
5. `forge perform MODEL SESSION -o DIR --video OUT.mov` renders everything and encodes ProRes 4444 with alpha and the
   recorded sound.

```json
{
  "speech": [[1.98, 2.18, "E", 0.8], [2.18, 2.22, "N", 0], [2.31, 2.80, "AO", 0.9]],
  "events": [{"start": 4.1, "end": 5.75, "expression": "smile"}]
}
```

`speech` is `[start, end, shapes, strength]`; shapes are A I U E O or N (closed), spread evenly over the span.
An expression is a name or a file of the model. `"openEyes": true` on an event keeps the eyes open during it: needed for star or heart pupils, which a smile or squint hides. A `note`
is ignored.

Models with `ParamA/I/U/E/O` get those; others get `ParamMouthOpenY` and `ParamMouthForm`. For any other mouth, say what
each shape sets: `"mouth": {"A": {"ParamX": 1}, "I": {"ParamY": 0.5}}`. `"N"` there is set whenever nobody speaks.

## Good to know

- VTube Studio's lip sync runs 150-200 ms behind the sound and opens the mouth on a closed "mmm".
- Word times from speech recognition can be up to half a second early. Read the spectrogram of `audio.wav` to place the
  mouth shapes, and check key frames before rendering everything.
- `forge record` polls expression states: VTube Studio has no event for them outside its beta.
- Rendering uses the CPU: allow several minutes for a minute of video.
- Recordings longer than a minute have not been tested yet.
