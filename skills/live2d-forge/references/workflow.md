# Building a model from nothing

The order that works. Adapt it, and go back a stage when a defect belongs there: a visual seam is a part problem (4), a tear
in motion is a mesh or keyform problem (5-6), jitter is physics (7).

| # | Stage | Result | Read | Exit check |
|---|---|---|---|---|
| 1 | Character spec | `art/<c>/character.md` | [art.md](art.md) | **the user approves** |
| 2 | Master illustration | one PNG, front view, 4K | art.md | **the user approves** |
| 3 | Decomposition plan | `art/<c>/decomposition-plan.md` | art.md | every motion has its parts and hidden areas |
| 4 | Parts | `art/<c>/layers.json`, `parts/` | art.md | `recomposite` clean; reviewed |
| 5 | Puppet | `forge art to_puppet`, `forge pack` | [rigging.md](rigging.md) | at rest identical to the master (`forge qa`) |
| 6 | Rig | deformers, keys, keyforms | rigging.md, [edit.md](edit.md) | each area reviewed; `forge check` has no errors |
| 7 | Physics | `cubism/*.physics3.json` | [physics-and-motion.md](physics-and-motion.md) | swing reads and settles |
| 8 | Expressions, motions | `cubism/*.exp3.json`, `*.motion3.json` | physics-and-motion.md | each reads at a glance |
| 9 | VTube Studio | `cubism/*.vtube.json` | physics-and-motion.md | tracking map complete |
| 10 | Ship | `forge pack PROJECT -o DIR` | [review.md](review.md) | final review clean, evidence shown to the user |

This is days of work for a rigger and a long job for an agent. Say so before starting, and offer a smaller scope (bust only,
one outfit) when that is what the user needs. A smaller scope never lowers the bar for what is built.

- Ask the user at the two approvals; after them, decide with renders and numbers.
- Look often: after each area `forge pack`, then `forge sweep` and close-ups.
- From stage 4 on, end every stage with [review.md](review.md). Never call a model finished while a blocker or major
  finding is open.
- Keep `decomposition-plan.md` and a short `rig-notes.md` (deformers, parameters, what each moves) current: they are your
  memory.
- Let the user see it move: `forge view PROJECT`.

What a complete rig covers: head X/Y/Z with every corner of the X-Y grid; per eye open, smile and eyeball; brows Y, angle and
form; mouth open x form; body X/Y/Z and breath; front, side and back hair and everything that dangles through physics; at
least neutral, smile, angry, sad, surprised and blush; an idle motion that loops.
