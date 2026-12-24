# Making the art

From an idea to layers that can be rigged. `forge art --help` lists every operation; each takes one JSON object, for example
`forge art info '{"path": "part.png"}'`. `generate` and `upscale` use Google's Nano Banana 3, need `GEMINI_API_KEY` and
cost money: ask the user first. Any other image tool works as well, the steps after it take plain PNGs. Art that already
is a layered PSD needs none of this: `forge unpack ART.psd -o PROJECT`, then `to_puppet`.

An image model draws better than code does: let it draw, complete and repaint, and use code to cut, place, scale and measure.

# Character spec and master illustration

Recommended human checkpoints: the user approves the character spec and the master illustration.
Everything after that should run without them, so get these two right.

## 1. Character spec

Write `art/<character>/character.md` with these sections, specific enough that two different image
generations would agree:

- **Identity**: name, age impression, personality in 3–5 words, the vibe the rig should convey
  (calm idle vs. bouncy idle).
- **Body**: height impression, proportions (head-to-body ratio), skin tone, build.
- **Face**: eye shape and color (iris pattern, highlight style), brows, mouth, distinguishing marks.
- **Hair**: color(s), length, every distinct lock group (bangs, side locks, back hair, ahoge, twin
  tails/braids), and how each should move. Hair is the biggest physics budget, so list it fully.
- **Outfit**: every garment layer from skin outward, materials (stiff vs. flowing), what moves.
- **Accessories**: each item, where it attaches, and whether it swings.
- **Toggles**: optional items (hat on/off, jacket on/off, alternative hairstyle, props) — each needs
  its own art, so decide now.
- **Expressions**: the set to support (at least neutral, smile, angry, sad, surprised, blush, plus
  any signature ones such as heart eyes or tears).
- **Palette**: 6–10 named colors with hex values.

## 2. Master illustration

One full-body, front-facing illustration that every part is cut from. Generate it with
`forge art generate` (Nano Banana 3), opaque or transparent background, at the largest useful size
(`image_size` "4K"; the full body must fit with margin).

It must be a *rigging* illustration, not a showcase pose:

- **Front-facing**, head straight (no tilt, no turn), eyes looking at the viewer, body symmetric
  enough that left/right parts mirror plausibly.
- **Neutral expression**: eyes fully open, mouth closed (mouth shapes are drawn later as separate parts).
- **Arms away from the torso** (a relaxed A-pose or hands slightly out), no crossed arms, no hands
  in front of the face or body. Every limb is later a separate part; overlaps make hidden areas
  the image model must invent.
- **Hair does not cover the eyes**; bangs may touch the brows. Locks that sway should hang freely,
  not tucked behind other parts.
- **Clean, separable shading**: anime cel or soft shading with crisp outlines; avoid heavy effects,
  glow, motion blur, speed lines, text, background props, cast shadows on the ground.
- **All toggled accessories present** in the master if they are part of the default look; optional
  ones get their own reference generations later.
- **Even lighting** from the front/top; strong rim light or colored lighting makes parts disagree.

Check before asking for approval:

1. `forge art info`: size, content box (margin on all sides), transparency.
2. Render the face crop at 100% (`forge art transform` crop) and inspect eyes, mouth, hairline.
3. Left/right symmetry of face and shoulders by eye; a tilted head ruins the face rig.
4. Every item in the spec is visible and recognizable.

Also keep a few reference generations for consistency — a back view of the hair and close-ups of
complex accessories — as `reference` inputs for later part generation. They are guides, not parts.

## 3. Canvas

`forge art new_project` fixes the canvas scale. Keep 1.0 when the parts take their visible pixels from the master
(`compose_stack`): scaling up adds no detail and blurs fine lines. So make the master large enough, 4K or more.

# Decomposition

Goal: a stack of parts that (1) recomposes into the master pixel for pixel where visible, (2) contains
every hidden area a deformation will reveal, and (3) is split exactly where the rig needs independent
motion. Let the image model draw, and measure with code.

## 0. How many parts

A full-body model of commercial quality has roughly **200–350 drawables**; under about 150 it cannot move like one. If the
user has a good model or a rigger's PSD, unpack it and read how its parts are cut and named.

## 1. The decomposition plan

Write `art/<character>/decomposition-plan.md` before generating anything. One table row per part:

| field | meaning |
|---|---|
| name | unique snake_case id, side suffix `_l` / `_r` (character's left/right) |
| group | slash path (`head/eye_l`), mirrors the rig's part tree. Every group (and every parent path) must be contiguous in draw order, like a PSD folder: the part tree cannot interleave groups, so a layer of another group between two members (e.g. the mouth between face base and nose) breaks the stacking after `forge art to_puppet`. Give interleaved layers their own group (`arms`, not `arm_l` + `arm_r`) |
| order | draw order, back to front (higher = in front) |
| box | master-pixel crop `[x, y, w, h]` the part is generated from (include all hidden extent) |
| visible | what of it is visible in the master |
| hidden completion | what must be drawn that the master hides, and **why** (which motion reveals it) |
| clip | the part it is clipped by (iris → eye white), if any |
| motion | the parameters/physics that will move it (decides the split and the completion) |
| variants | extra states drawn as separate parts (closed eye, mouth shapes, toggles) |

### Splitting rules

Split where motion differs; never split for its own sake.

- **Every independently moving thing is its own part**: each hair lock that swings separately, each
  ribbon tail, each accessory that dangles, each limb segment that bends (upper arm / forearm / hand,
  thigh / shin / foot), each garment layer that moves against the body (skirt, coat tails, sleeves).
- **Long swinging strands** (locks, twin tails, braids, ribbons, ties) are single parts that the rig
  later skins into a rotation chain (Cubism *Skinning*). Do not cut them into segments yourself; give
  them their full length including the part hidden behind other parts.
- **Left and right are always separate** (eyes, brows, ears, arms, side locks, legs).
- **Front and back of the same object are separate** when something passes between them
  (back hair vs. front hair with the face between; collar front vs. back; skirt front vs. lining).

### Standard face set (per side where applicable)

Typical for commercial models:

- Eye: `eye_white`, `eye_white_shade`, `iris`, `iris_shade`, `pupil`/`iris_detail` as drawn,
  `highlight_1`, `highlight_2` (iris, shade and highlights clipped by eye white), `lash_upper`
  (upper lid line), `lash_upper_extra` (lash flicks), `eyelid_fold` (double lid), `lash_lower`,
  `eye_corner`. Variants: `lash_closed` (closed-eye line), optional smile-closed line.
  A good eye takes a dozen drawables or more.
- Brow: `brow` (one per side).
- Mouth: `mouth_inner` (cavity, also the clip shape), `teeth_upper`, `teeth_lower`/`fang`, `tongue`,
  `lip_upper`, `lip_lower`, `mouth_shine`. Variants: open shapes A/I/U/E/O are produced by deforming
  these parts; draw the cavity, teeth and tongue as if the mouth were wide open.
- Face: `face_base` (skin, full head shape up to the hairline and under the bangs), `nose`,
  `blush` (+ `blush_lines`), `face_shadow` (hair shadow on the face, clipped by face), `ears`.
- Hair: `bangs_*` (3–7 locks), `side_*_l/r`, `back_hair` (+ separate swinging back locks),
  `ahoge`, `hair_shadow_*` (shadows the hair casts, clipped by what they fall on).

### Body set

`neck`, `neck_shadow`, torso garments from inside out (`body_base`, `shirt`, `shirt_shadow`, `collar`,
`tie`/`bow` pieces), `chest` (separate if it should bounce), `arm_upper_*`, `forearm_*`, `hand_*`
(fingers separate only if they move), `sleeve_*`, `skirt`/`shorts` (+ lining and front/back panels if
they swing), `thigh_*`, `shin_*`, `foot_*`, accessories each separate.

Per garment (minimum for anything that should move believably; see [rigging.md](rigging.md) §9): back collar or back
panel, torso, front panel, collar / tie / bow pieces (knot and each tail separate), upper sleeve, lower
sleeve, cuff, skirt back, skirt front, trims. Every outfit gets this split, not only the default one.
Wrapping accessories (choker, collar, belt, cuffs, garters) are split into a **front half** and a
**back half** (the back half drawn behind the neck/waist/wrist, completed where the body hides it).
The body under clothes is completed at the shoulder cap, armpit and neck root so a raised arm or a turned
head never uncovers a hole; the upper arm reaches into the shoulder, the forearm into the elbow.

### Hidden completion (amodal) rules

Draw every area a motion can reveal, plus a margin:

- `face_base` continues under bangs and side hair up to the hairline; head turns and hair sway show it.
- `eye_white` and `iris` are complete ellipses/circles under the lids; blinking and eye movement show them.
- `mouth_inner`, teeth and tongue are drawn for a fully open mouth.
- `neck` continues up under the chin and down under the collar; head tilt shows it.
- `back_hair` continues behind the head and shoulders; anything in front can move away.
- Limb parts continue under sleeves/garments into the joint (overlap ~10–15% of the part length)
  so bending never opens a gap.
- Garments continue under accessories and under arms that rest in front of them.
- A part never needs completion where nothing in front of it moves and it does not move itself.

## 2. Extracting one part

Work **front to back** (highest draw order first), recorded in the plan. Every part extracted before
a given part is drawn in front of it, so it can be passed as an occluder to the assertion: the check
then compares exactly the pixels that should match. In particular, extract overlays (blush lines,
hair shadows on the face, highlights) before the base they sit on. For each part:

1. **Crop**: `forge art transform` the master to the part's box plus ~8% margin, keeping an aspect ratio
   the image model supports (pad the box to 1:1, 3:4, 4:3, 9:16, …). Record the exact box.
2. **Guide** (optional, recommended for hair locks and small items): `forge art guide` on the same crop,
   outlining the target with a polygon, `dim_outside` true. Guide = prompt input only.
3. **Generate** with `forge art generate`, `background: "transparent"`, `image_size` large enough that
   the part ends at ≥1× the final canvas scale, the crop as a `reference` input (plus the guide and
   up to a few already-accepted neighbouring parts for consistency). Prompt template:

   > Extract only the {part description} from this illustration as an isolated layer on a transparent
   > background. Keep every visible pixel of it exactly as in the illustration — same position, scale,
   > line art, colors and shading; do not redraw, restyle or move anything. {Hidden completion: e.g.
   > "Complete the forehead and skin that the bangs hide, up to the hairline, matching the existing
   > shading."} Do not include {neighbouring parts that must not be included}. Output the full crop
   > frame with everything else transparent.

   For hard extractions (fine locks, semi-transparent items) use `thinking_level: "high"`.
4. **Assert** with `forge art compare_part` (the part, the master, the box; occluders = already-extracted
   parts that are drawn in front of it). Its `findings` also flag too few pixels compared (the part is not
   on its master content — the numbers would mean nothing) and a part cut off by the box where the
   master continues (the box missed part of its extent). Every finding is fixed (regenerate, fix the
   box) or refuted with the heatmap; then look at the part yourself. Accept when:
   - `aspectError` < 0.01 (otherwise the output frame does not match the crop — regenerate),
   - `mismatchFraction` ≤ 0.02 at tolerance 24 and the heatmap shows no structured red. Calibrated on
     Nano Banana 3: a correct extraction scores ~1–1.5%, all of it thin lines along outlines and
     line art (resampling); a shifted or redrawn part scores 40%+ with red filling whole regions.
     `interiorMismatchFraction` ignores a 2 px band at the silhouette and should be similar or lower.
   - Red over areas you deliberately excluded (marks drawn on top, shadows) means those overlays were
     not passed as occluders — extract them first, then re-run the check; it is not a model failure.
   - `spillPixels` ≈ 0 (no content outside the master silhouette, except declared toggles),
   - the hidden completion exists and looks right — look at the part image itself.
   `forge art info` → `edgeFringe.fractionStrayOver64` above ~0.02 means some edge pixels differ from every
   nearby opaque color: view the part over a contrasting color and zoom on those edges. A real halo
   (background color in the edge) means regenerate; faint skin-colored anti-aliasing just outside a
   dark outline is harmless when skin lies underneath.
5. **Fix by regenerating**, never by editing pixels: tighten the prompt (name what was wrongly
   included/excluded), add or sharpen the guide, add the previous attempt as a reference with a
   correction instruction, or use hard-mask editing (`base` + `mask`, white = may change) to redo
   only a region while keeping the rest identical.
6. **Compose** the whole stack with `forge art compose_stack` (every part visible at rest, in draw order, with
   its clipping parent): for each pixel the master shows it decides which single part owns it — the
   front-most part whose generated shape covers it, except near part edges, where the master's outline
   goes to the part it belongs to even when the generated shape misses it by a pixel or two, and the
   anti-aliased edge is split between the front part and the one behind. The owner takes the master's
   pixel; parts behind keep their generated pixels there (the hidden completion); a part whose
   generated shape covers what the master shows as something else simply drops those pixels. So judging
   a generated part is about its **shape** (does its silhouette follow the master, including where it
   meets neighbours — a large `droppedPixels` means too big, a cut edge where the master continues means
   too small) and its **hidden completion** (does it continue plausibly, with matching colour, where
   something in front hides it). Do not compose what the master does not show at rest: variants
   (closed-eye lines, mouth interior, teeth, tongue, toggles) are placed as generated. Overlays (blush,
   cast shadows, line art drawn mostly semi-transparent) keep their generated pixels, so their strength
   must match the master — check them in the recomposite heatmap.
   **Draw order follows the master**: where the master draws A over B (anime brows over the bangs,
   hair strands over the eyes), A must be in front of B, or B owns A's pixels and carries a copy of A.
   After any change to order or to a part, recompose the whole stack.
   **Check motion, not only rest**: the stack recomposes into the master almost exactly by construction,
   so the rest check proves little. Shift each part that the rig will move by a few pixels (and hide
   it) and look at what the parts behind show where it was: a copy of its outline, a hard edge or a
   hole is a defect.
7. **Place** the composed part with `forge art place_part` (name, group, order, clip, visibility). Use canvas
   scale 1.0 (the master's resolution): the visible pixels come from the master, so upscaling adds no
   detail, and the render scaling it back down blurs fine lines (laces, chains, stripes).

## 3. Whole-stack checks

After all parts (and after each group, to catch problems early). `forge art recomposite` lists findings and each
defect region with the layers there. Then have the stack reviewed ([review.md](review.md)).

- `forge art recomposite` with every default-visible part in draw order: `coveredFraction` ≥ 0.999,
  `holePixels` ≈ 0 outside anti-aliased edges, `mismatchFraction` ≤ 0.01, `spillPixels` ≈ 0.
  Holes mean a missing part; mismatches show where parts disagree with the master or each other.
- Find holes on a contrasting background (composite the stack over magenta): every hole is a joint
  that does not overlap (a hand whose wrist fades out instead of reaching into the arm, a neck that
  stops at the collar line, a sleeve whose box cut off the shoulder cap). Fix by enlarging the box
  and regenerating; ask for overlaps "fully opaque to the edge, no fading" — "fading naturally" in a
  prompt produces a transparent gradient that leaves a gap.
- Seams: in the heatmap, look along the boundaries between neighbouring parts; a line of red means
  two parts disagree about the shared edge — regenerate the worse one with the other as reference.
- Count drawables against the targets in section 0 and check every plan row is placed.
- Variants (closed eyes, mouth parts, toggles) are compared against their base part's box with
  `forge art compare_part` for alignment (expect mismatch where the variant differs by design; check that
  the unchanged surroundings match).

## 4. Image model notes

- Nano Banana 3 returns a real RGBA PNG when the prompt asks for "a fully transparent background
  (real alpha channel, PNG)" — in the Gemini app as well as through `background: "transparent"`.
- The Gemini app returns 2048×2048 for a square input; through the API choose `image_size` so the
  part ends at ≥1× the final canvas scale.
- Hidden completion works well when the motion reason is stated: asked to continue the forehead under
  the bangs, it draws the full head shape up to the crown with matching shading.
- In the Gemini app, download with "Download full-size image" (the preview is smaller).
- Limb and skin parts whose prompt says "bare skin" or "remove the sleeve/shirt" are often refused as
  unsafe. Frame them as "layer separation for a Live2D rig of a fully clothed character", name the
  segment ("the arm from the sleeve edge to the elbow") and say the clothes are on other layers.
- Parts under clothing come back without the cast shadow the clothing throws on them (under sleeves,
  shirt hem, skirt hem); ask for it explicitly or the recomposite shows a lighter band there.

## 5. Common failures

| symptom | cause | fix |
|---|---|---|
| structured red across the whole part | model redrew/restyled instead of extracting | stress "exact pixels, no redraw", lower creativity by giving the crop as the only reference, regenerate |
| aspectError large | output frame ≠ crop frame | pad the crop to a supported aspect ratio and request that ratio |
| neighbour included | ambiguous description | name the neighbour explicitly as excluded; add a guide polygon |
| missing hidden area | completion not requested or too vague | state exactly what to complete and why (the motion) |
| halo / matte edge | background color baked into edge pixels | regenerate with transparent background stated twice; check edgeFringe |
| left/right swapped | character vs. viewer side confusion | always describe sides as "the character's left (viewer's right)" |
| lock parts overlap wrongly | draw order unclear in the plan | fix `order` in the plan; re-place |
