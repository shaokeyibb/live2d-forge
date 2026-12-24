# Model review

Tools measure; **you judge**. Numbers (`forge qa`, `forge art compare_part`, `forge art recomposite`, `forge check`)
point at suspicious places, but no number covers line quality, a cut edge showing, a lifeless turn or a
wrong shadow, and an empty finding list never means "good". The bar is a commercial model: anything a
viewer would notice in VTube Studio is a defect.

## Why this protocol exists

The author of a model is the worst reviewer of it: under time pressure they look at thumbnails, file
real defects as "known gaps", and report success. Floating forearms, open
knees and heads that lift off the neck get rendered, and missed. So:

1. **Review is done by someone who did not build it** (section 1).
2. **Every view is full size or a close-up** — never judge from a sheet of thumbnails.
3. **Every claim has evidence** — an image path in the review log.
4. **Every finding is fixed or refuted with evidence**; "acceptable for now" is not an outcome. Only
   the user can narrow scope (e.g. skip a hat); that removes items, it never lowers the bar for what
   is built.

## 1. Independent reviewer

When a stage is done, hand review to a fresh agent (in Claude Code: the Agent tool, a new
general-purpose agent — never a fork, which inherits your view). Give it **only**:

- the path of this file and the stage to review,
- the project dir, the master image, a commercial reference model3.json, and `scope.md` in the
  project (what the user explicitly excluded, e.g. "no hat"; anything in the master or spec
  that is missing and not listed there is a blocker),
- how to run `forge`,

and **not** your opinion, your known issues or what you changed. Ask for problems, ranked, each with an
image path, and tell it that finding nothing means it did not look closely enough. Template:

> You are reviewing stage {stage} of a Live2D model for commercial quality. Read
> `{path of review.md}` and follow it exactly. Project: {dir}. Master: {png}. Reference
> model: {model3}. Tools: {how}. Render everything yourself at full size and in close-up, compare with
> the master and with the reference at the same parameter values, and write every problem you find to
> {dir}/review/{stage}-{n}.md as `- [severity] what / where / evidence image path`. Do not fix anything.
> Assume there are problems; a review that finds none must show the close-ups that prove it.

Then fix every item, and send a **new** reviewer (not the same one) to re-review; repeat until a review
comes back with nothing above "nit". Keep each review file.

## 2. How to look

- **Full canvas at master resolution** (`forge render --size` = the master size) next to the master — not 768 px.
- **Close-ups by area**: `--region` on the face, neck/collar, each shoulder and sleeve, each elbow,
  wrist and hand, the waist/hem, each knee, each foot, hair edges. 400–600 px per area.
- **Side by side with the reference** at the same parameter values (`forge sweep` with
  `--reference` frames it on the same body area). "Worse than the reference" is a finding.
- **Each parameter at min, middle and max**, close-up on what it moves (`forge sweep` with `region`);
  combined poses for the head (AngleX ± with AngleY ±) and body (BodyAngleX/Z with AngleX).
- **Motion over time**: `forge check`, and renders of the idle motion at several times.
- Run `forge qa` (with `--reference`) first for pointers; then open every image it writes —
  overview, pose sheet, pose close-ups, every `region_NN.png` — and go beyond it.

## 3. Checklists

Look for each item explicitly; write down what you checked even when it is fine.

### Parts and stack (before `forge art to_puppet`)
- each part: complete silhouette, no cut edge where the master continues, hidden completion present
  and plausible, no halo/matte, same line weight and shading as the master, no invented details;
- joints: each limb segment overlaps the next (elbow, wrist, knee, ankle, neck under head/collar);
- cast shadows present (under sleeves, hems, chin, hair on face);
- recomposite: no holes, seams or color bands; every plan row placed; nothing skipped silently.

### Rest pose (after `forge art to_puppet` / build)
- identical to the master at full size: no missing, floating or shifted pieces, no gaps, no edge
  fringe, no color differences, draw order right (eyes above face, hair layers, arms vs. body);
- clipping right (iris inside eye white, shadows inside their base).

### Each parameter
- **Head turn (AngleX/Y)**: pseudo-3D — features move more than the face outline, front hair more than
  back hair, the far side compresses; the head stays on the neck, no neck stump or cut edge appears,
  ears and hair keep their shape; amplitude similar to the reference.
- **AngleZ / body**: rotation about a plausible joint; feet stay planted for body motion; no joint opens
  (shoulder, waist, knee); clothes follow.
- **Eyes**: lids close by deformation (upper lid travels down to the lower lid), closed line in the
  right place, no iris peeking through; smile shapes; eyeballs move and stay clipped; highlights
  follow.
- **Mouth**: opens by deformation into a believable shape, cavity/teeth/tongue clipped inside, MouthForm
  corners up/down; lip sync range.
- **Brows**: move with Y/angle/form, stay above the eyes.
- **Breath**: shoulders/chest move subtly, nothing tears.
- **Every parameter**: no tearing, no triangle spikes, no stretched texture, left/right symmetric where
  mirrored.

### Joint stress matrix and variants
- Every outfit / hairstyle / toggle variant is reviewed, not only the default.
- For each variant, full-resolution close-ups of shoulder, armpit, neck root and waist at: rest,
  ArmLA/ArmRA ±max, hand tracking on, every arm pose, BodyAngleX ±max, BodyAngleZ ±max, AngleX ±30.
  Any gap, flat cut, square notch, floating sleeve or seam line is a blocker.
- Wrapping accessories (choker, belt, cuffs) at AngleX / BodyAngleX ±max: the band must wrap (back half
  behind, side visible), not slide over the body as a flat strip.
- `forge rig` clean (one skeleton, no dead levels, no per-variant duplicated chains).

### Physics, expressions, motions
- swing reads clearly, settles, no jitter, no clipping through the body;
- each expression reads at a glance and matches its name; idle loops without a jump.

### Coverage
- every VTube Studio tracking parameter bound and doing something (`forge qa` lists unbound required
  and unbound declared parameters — declared but dead parameters are findings too);
- counts vs. the reference (`forge rig`): parts, drawables, deformers, physics groups, expressions.

## 4. Review log

`review/<stage>-<n>.md` in the project, one line per finding:

```
- [blocker] forearm_l floats 60 px right of the elbow at rest / arm_l / review/img/rest_elbow_l.png
- [major]   AngleY=30: head lifts off the neck, neck stump visible / neck / review/img/angley30_neck.png
- [nit]     slight line-weight change on the sleeve hem / sleeve_l / review/img/sleeve_l_hem.png
```

Severities: **blocker** (obviously broken at a glance), **major** (a viewer notices in use), **minor**
(visible on close inspection), **nit**. The author answers each line with `fixed (image)` or
`not a defect because … (image)`. A stage is done when a fresh reviewer finds nothing above nit.

## 5. Reporting to the user

Show the user the evidence, not a summary of it: the full-size rest render, the pose close-ups and the
last review file. State plainly what is still wrong. Never call a model done, usable or a smoke success
while a blocker or major finding is open.
