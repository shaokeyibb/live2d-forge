# Rigging

You author every number; `forge` gives you Cubism-Editor-style operations ([edit.md](edit.md)), the official runtime to
look at, and measurements. Work in small loops: edit, `forge pack`, look and measure, edit again.

Start from a puppet: `forge unpack` for an existing model, `forge art to_puppet` for new art. `forge rig PROJECT` gives
its structure in numbers. If the user has a good finished model, unpack it too and read the same area of its rig before
building yours: how parts are nested, which parameters move them and how far.

## 1. Deformer architecture

Build top-down; every level carries what is below it. A typical commercial chain:

```
Warp_Body (BodyAngleX/Y/Z, Breath)
└─ Rot_Neck / Warp_Neck
   └─ Rot_Head (AngleZ)                      pivot at the chin/neck joint
      └─ Warp_FaceXY (AngleX × AngleY)       the pseudo-3D turn of the whole head
         ├─ Warp_Face (face base, nose, mouth area)
         ├─ Warp_EyeL / Warp_EyeR (EyeLOpen, EyeLSmile, EyeBallX/Y via iris warp)
         ├─ Warp_BrowL / Warp_BrowR (BrowLY, BrowLAngle, BrowLForm)
         ├─ Warp_Mouth (MouthForm × MouthOpenY)
         ├─ Warp_HairFront / Side / Back (+ physics output parameters)
         └─ ears, accessories …
   arms: Rot_UpperArm → Rot_Forearm → Rot_Hand (pivots at shoulder, elbow, wrist)
```

- `create_rotation` for joints (pivot = joint position in canvas px); `create_warp` for anything that
  bends or turns in pseudo-3D. Give every deformer a readable `id` (`Warp_FaceXY`, `Rot_Head`).
- Rotation deformers only take position and orientation from a parent warp, not its shape; put shape
  deformation in warps.
- A warp's lattice density sets how smooth its deformation can be: 2–3 cells for small parts, 4–6
  for the face XY warp and big garments.

## 2. Parameters and bindings

- Use the Cubism standard ids and ranges (already seeded): AngleX/Y/Z ±30, EyeLOpen 0..1 (default 1),
  EyeBallX/Y ±1, BrowLY ±1, MouthForm ±1, MouthOpenY 0..1, BodyAngleX/Y/Z ±10, Breath 0..1,
  HairFront/Side/Back ±1. VTube Studio maps face tracking onto exactly these.
- `bind` creates keys at the parameter's min / default / max, each equal to the current shape (nothing
  moves until you edit a keyform). `add_key` inserts an interpolated key (binding first if needed).
- Bind an object to two parameters (e.g. Warp_FaceXY to AngleX and AngleY) to get a grid: one keyform
  per key combination. Corner keyforms (AngleX 30 + AngleY 30) must be authored, not left as copies.

## 3. Writing keyforms

Shapes at a key are written with the operation `keyforms`, in canvas pixels, for warps and drawables alike. Rotation
deformers hold `originX`, `originY`, `angle` and `scale` per cell: write them with `set`. `forge rig PROJECT ID` shows the
axes and keys; with one axis [-30, 0, 30], cell 2 is the +30 key.

Compute keyforms, do not guess: read the rest points, transform them with a formula you can explain
(e.g. AngleX: shift columns by a profile that is strongest in the middle and compress the far side for
perspective; AngleY: shift rows similarly; EyeLOpen 0: move the upper lid rows down onto the lower
lid), write them, then measure.

## 4. Measuring

- `forge sweep` a parameter across values with `--region` on the area; compare with the same sweep on a
  reference at the same parameter values.
- `forge drawables` at two poses gives exact bounding boxes: measure displacement per unit of
  parameter, left/right symmetry (mirrored parameters should give mirrored displacements), and that
  closed eyes really close (upper and lower lash boxes meet).
- Normalize against size when comparing with references (e.g. face-width fractions), since canvases
  differ.

## 5. Validating

`forge qa PROJECT --reference MODEL` after each area: it renders the rest pose
against the master and every bound parameter at its extremes, and reports detached pieces, holes,
head turns without parallax (a head sliding as one block), eyelids/mouth that only switch opacity,
body bands moving far more than the reference (feet must stay planted when the body tilts), and
required VTube Studio parameters left unbound. These are pointers, not a verdict: open its pose
close-ups, then review the area as in [review.md](review.md) before moving on.

`forge check` after each area (build first). Blocking problems (non-finite vertices, zero-area
triangles) must be fixed. Warnings (flipped or collapsed triangles) are acceptable only where you
intend a fold — usually they mean an over-pushed keyform or a mesh too coarse for its motion.

## 6. Symmetry and seams

- Author one side, then `mirror_keyforms` onto its counterpart (warps with the same lattice size, or
  rotations): displacements are reflected in world space onto the target's own rest shape. Rename
  side-specific parameters with `parameterMap` (`{"ParamEyeLOpen": "ParamEyeROpen"}`) and list in
  `flip` the parameters whose sign reverses across the mirror (`ParamAngleX`, `ParamBodyAngleX`,
  `ParamEyeBallX` when the target shares the axis). Check the result with `forge drawables`: mirrored
  parameters should give mirrored displacements.
- `glue` welds seams between meshes that must not separate (sleeve ↔ arm, limb segments, a strand
  split in pieces): pairs are vertices within `tolerance` px at rest (or explicit `pairs`), each side
  pulled toward the other by its weight (0.5 / 0.5 = meet in the middle; 1 / 0 = A follows B). Commercial
  rigs have a hundred or more.

## 7. Long strands and the face turn

- `skin` (Cubism skinning) turns one long drawable — a hair lock, twin tail, braid, ribbon tail — into a
  chain: the mesh is cut per bone, nested rotations get a pivot at each joint, seams are glued. Give
  `joints` along the strand's centre line (root first, 3–6 bones) or `root` + `segments`. Then `bind` each
  rotation to the strand's sway parameter and give lower joints larger angles (the swing accumulates).
  Commercial models skin most long hair and ribbons.
- `face_xy` writes all nine AngleX × AngleY keyforms of the face XY warp from an ellipsoid turn of its
  rest lattice — the Cubism Editor's face XY auto generation, as a starting point. Directions follow
  the official convention (AngleX + moves the face toward canvas +x, AngleY + moves it up). Calibrate
  `angle` against a reference: measure the eye-centre displacement at AngleX = 30 with `forge drawables`
  and divide by face width on both models. Then refine by hand: features need extra travel (they sit in
  front of the face surface), hair behind the face moves opposite, and the neck must be rigged so the
  chin never uncovers a gap.

## 8. What makes motion believable

These are the mechanisms behind "fluid and believable"; a rig without them looks cheap however many
parameters it has. Measure your result against a commercial reference in motion (`forge play`).

- **Head turn = per-region perspective, not one warp.** Every region (face, each eye, nose, mouth, brows,
  front hair, side locks, each ear, back hair, tails) gets its own AngleX × AngleY warp under the head warp,
  turned by a depth factor: the nose moves most, then mouth and near eye, then far eye and front hair, then the
  face outline; ears and side locks clearly less, back hair hardly, long tails slightly the other way.
  Parts must deform (far side compresses), not slide. AngleY moves the features much less and leaves the
  head outline almost fixed; hair behind moves the opposite way.
- **Head and body through physics.** Feed tracked AngleX/Y/Z into pendulums whose outputs are AngleX/Y/Z
  themselves (start near mobility 0.7, delay 1, acceleration 1; output scale ≈ the parameter range) and
  BodyAngleX/Y/Z (reflected, a fraction of the head). The head lags, overshoots and settles; raw tracking never drives
  the mesh directly.
- **Blink is lid deformation.** Mesh keyforms on every eye drawable for EyeOpen (0 / 1 / >1 for wide): the
  upper lash travels down and bends into the closed arc; the iris and highlight are masked
  by the eye white so the lid covers them; the lower lash rises a little; the brow drops slightly. No
  open/closed opacity switch. Cross EyeOpen with MouthForm (smile squints).
- **Mouth opens from a line.** Lip line, upper lip, lower lip, interior, teeth, tongue as meshes with
  MouthOpenY × MouthForm keyforms; at 0 everything is squashed onto the closed line, opening drops the lower
  lip; MouthForm −1 = O, +1 = wide smile, on the same meshes.
- **Secondary motion bends.** A lock is driven by 2 outputs of a 3-vertex pendulum (one for the root,
  one for the tip) and its mesh keyforms bend it (tip moves more than root); long strands are skinned
  4–5-joint chains with one pendulum vertex per joint. Inputs: AngleX, AngleY, AngleZ and a little Breath,
  mirrored (Reflect) for the other side. Clothes get their own X and Y pendulum pairs. Ears and eyeballs
  take EyeOpen as an input (twitch / wobble on a blink). Breath reaches hair, clothes and arms.
- **Seams and masks.** Glue every seam that bends (sleeve↔arm, lock pieces); mask irises, highlights and the
  mouth interior.
- **Art follows from this.** Plan decomposition from these mechanisms (eye in 5–7 layers with a lash that can
  become the closed line, mouth as squashable layers with the closed line separate, hair in locks with root
  overlap, completed hidden areas) before generating any part.

### Tools for these patterns

- `head_turn` — the per-region perspective turn: one warp per head region (face, nose, mouth, each eye,
  each brow, bangs, side locks, ears, back hair) bound to AngleX × AngleY, placed on a head ellipsoid at its
  depth. Check the result against the order above with `forge drawables` at AngleX 0 and 30.
- `forge art edge` + `keyforms` — blinks as lid deformation (fit the upper lash's lower edge and the
  lower lash's upper edge with a quadratic, close to a line a third of the way down; `shift_curve` the
  lashes, `squash` the eye white onto the line minus 2 px), mouths from a line (`squash` onto the upper
  lip's lower edge), hair and ears that `bend` from the root.
- `mask` — iris and highlights clipped by the eye white.
- `forge play --reference MODEL` — judge in motion, side by side with the reference, never from
  static sweeps alone. A turn that measures right but reads weak points at the art (head resolution, how
  much parallax the hair gives), not the rig.

## 9. Structure rules

A model that moves stiffly or tears at the shoulders usually has the wrong structure; no tuning of keyforms fixes that.
`forge rig PROJECT` checks the first two automatically.

- **One body skeleton.** Body XY → Body Z → Breath → upper body → neck (rotation, pivot at the neck
  root) → head. Legs, every garment of every outfit, the neck, accessories and the arms hang on that one
  tree. With a second body chain, the seams between the two open as soon as anything moves.
  Root-level arm rotations or small props that key BodyX/Y/Z themselves (Hiyori, Natori) are fine.
- **No dead levels.** A warp bound to no parameter does nothing but hide where a part is attached.
- **One arm set for every mode.** Rotation chain shoulder → elbow → wrist, upper arm / forearm / hand
  skinned or glued on it, sleeves glued to the arm. Hand tracking, arm poses and manual ArmLA/LB all
  drive that same chain; hand shapes are mesh keyforms or a few swap meshes on the hand bone. Never one
  arm copy per outfit or per pose.
- **Outfits share the skeleton.** An outfit is a set of parts switched by opacity, hung on the shared
  deformers (one X×Y warp per garment under the body warps). Deformers that carry shared drawables never
  belong to a variant's Part.
- **Garments are split by layer, not simulated on one mesh.** Back collar / back panel → torso →
  front panel → collar, tie, bow → upper sleeve, lower sleeve, cuff → skirt back, skirt front → trims.
  Each piece gets its own X×Y warp and its own physics pair.
  One very dense warp over a whole-outfit mesh is the symptom of a missing split.
- **Wrapping accessories have two halves.** Collars, chokers, belts, cuffs, garters: a front half drawn
  over the body and a back half drawn behind it, hung on the part they wrap (the neck for a choker). On a
  turn the halves move opposite and the band shows its side; one flat strip slides over the neck.
- **Joints overlap and are glued.** The torso is painted under the shoulder, armpit and neck root (hidden
  completion), the limb over it; every bending seam is glued.

## 10. Exporter and runtime traps

- The Cubism 5.0 exporter demotes a parameter key that sits within ~0.0015 of a geometry key.
  Treat any "Demoted" notice from `forge pack` as a build failure.
- Opacity switches: a window ≥ 0.002 wide, placed just off the round value (0.503, not 0.5), ≥ 0.002
  from any geometry key, so tracking or an expression that rests exactly on 0.5 never shows a half blend.
- Where two shapes coincide (eye open → closed line, mouth line → open mouth, arm rest → arm pose), cut
  hard inside such a window instead of cross-fading: a cross-fade shows both shapes at 50 %.
- Draw orders must be integers.
- Resample art premultiplied (`RGBa`), or edges get dark fringes.
- A knee bending inward is the mirrored outward swing, not a new keyform set.
- Motions must never hold the body perfectly still: add a slow small sway on head X / body Z / body X
  axes the motion does not drive. Check motion semantics by eye (a wave must actually wave).
